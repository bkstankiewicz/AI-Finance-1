# market-data-service-v2

## Normalizacja quote ([app/normalization/quote_normalizer.py](app/normalization/quote_normalizer.py))

Surowe odpowiedzi Alpha Vantage, Finnhub i Twelve Data są mapowane do `MarketDataTick`
([app/normalization/market_data_models.py](app/normalization/market_data_models.py)).
Każdy dostawca ma własną klasę implementującą abstrakcyjne
`QuoteNormalizer.normalize(quote, provider, symbol, received_at=None)`.
`source` i `asset_class` są brane z klasy providera (`provider.SOURCE`, `provider.ASSET_CLASS`).

| Pole formatu docelowego | `MarketDataTick` |
|---|---|
| `provider` | `source` (`ALPHA_VANTAGE` / `FINNHUB` / `TWELVE_DATA`) |
| `asset_class`, `symbol`, `currency`, `bid`, `ask`, `last` | te same pola |
| `provider_timestamp` | `timestamp` (UTC, tz-aware) |
| `received_at` | `extra["received_at"]` (ISO, UTC) |
| `raw_payload` | `provider_payload` (surowa odpowiedź bez zmian) |

### Brak bid/ask – przyjęte mapowanie

- Gdy dostawca zwraca obie strony (`bid` i `ask`): `mid = (bid + ask) / 2`.
- Gdy dostawca **nie** zwraca bid/ask: `bid = ask = None` (nie zgadujemy spreadu),
  a `last` jest używany jako `mid` i `spot`.
- `spot = mid` zawsze, żeby konsumenci v1 (pricing) mieli jedną cenę referencyjną.
- Brak jakiejkolwiek ceny → `NormalizationError`.

### Mapowanie per dostawca

| Dostawca / endpoint | `last` | `bid` / `ask` | `timestamp` | `currency` |
|---|---|---|---|---|
| Finnhub `/quote` | `c` | brak | `t` (Unix s) | `USD` (free plan tylko US) |
| Twelve Data `/quote` | `close` | brak | `last_quote_at` (Unix s; fallback `timestamp` = początek świecy dziennej) | `currency` (tylko akcje) / część symbolu po `/` (FX, XAU) |
| Alpha Vantage `GLOBAL_QUOTE` | `05. price` | brak | `07. latest trading day` (00:00 UTC) | `USD` dla symboli bez sufiksu giełdy, inaczej `None` |
| Alpha Vantage `CURRENCY_EXCHANGE_RATE` | `5. Exchange Rate` | `8. Bid Price` / `9. Ask Price` | `6. Last Refreshed` (UTC) | `3. To_Currency Code` |
| Alpha Vantage commodity (`WTI`, `BRENT`, ...) | najnowszy `data[].value` różny od `.` | brak | `data[].date` (00:00 UTC) | `USD` |
| NBP `/exchangerates/rates/A/{code}/last/1/` | `rates[0].mid` (fixing) | brak (tabela C: `bid` / `ask`) | `rates[0].effectiveDate` (00:00 UTC) | `PLN` |
| ECB `/data/EXR/D.{code}.EUR.SP00.A` | ostatnia obserwacja SDMX-JSON (kurs referencyjny) | brak | data obserwacji `YYYY-MM-DD` (00:00 UTC) | część symbolu po `/` (`XXX`) |

Brak znacznika czasu u dostawcy → `timestamp = received_at`.

## Polling scheduler ([app/scheduling/polling_scheduler.py](app/scheduling/polling_scheduler.py))

- Jedna klasa (i jeden wątek) na źródło: `AlphaVantageScheduler`, `FinnhubScheduler`, `TwelveDataScheduler`, `NBPScheduler`, `ECBScheduler`
  (baza `SourcePollingScheduler`: `PROVIDERS` asset_class → provider, `NORMALIZER`, limity z `config.py`).
  `PollingScheduler` trzyma wszystkie i tworzy wątki (`threads(stop)`), ticki (`MarketDataTick`) idą do callbacku `on_tick`.
- Subskrybenci: `replace_subscribers(kind, counts)` – pełny snapshot jednego rodzaju (`WATCHLIST`, `TRADES`) jako event
  w `queue.Queue`; liczniki zmienia tylko wątek pollingu. Symbol bez subskrybentów nie jest pollowany.
  Nowy symbol jest pobierany od razu, bez czekania na rundę.
- Źródło jest zawsze jawne – bez domyślnych symboli i preferencji: watchlista podaje `source`, trade ma
  `Trades.market_data_source`. `PollingScheduler.validate(source, asset_class, symbol)` sprawdza: źródło istnieje,
  ma klucz API, obsługuje asset class i symbol (`provider.supports_symbol`).
- Symbol, dla którego API zwróciło `PREMIUM` / `NO_DATA`, trafia do `rejected` i nie jest już odpytywany, dopóki ktoś go subskrybuje.
- `probe(source, asset_class, symbol)` (wątek API, `POST /market-data/watchlist/check`): jedno zapytanie przed dodaniem do watchlisty.
  Tick jest publikowany, a event `PROBE` w kolejce liczy zapytanie do `requests_today` i „zasiewa” `_quotes` – subskrypcja
  w ciągu `PROBE_TTL` (5 min) nie robi drugiego zapytania (ważne przy Alpha Vantage 25/dzień); kolejny poll w normalnej rundzie.
  Ten sam `probe(..., last_timestamp)` obsługuje ręczny refresh symbolu już subskrybowanego – wtedy event `PROBE` przechodzi przez
  `_is_repeated` (jak zwykły poll), a tick nie jest publikowany, gdy czas notowania = `last_timestamp`.
- Zamknięty rynek (`_is_repeated`): tick z tym samym czasem notowania u dostawcy co poprzednio nie jest publikowany
  (ani SSE, ani DB – ostatnie notowanie zostaje w `latest`/replay, więc PnL ma ciągłość). Gdy notowanie stoi dłużej niż
  `MARKET_CLOSED_AFTER` (15 min), symbol trafia do `market_closed` w statusie i jest sprawdzany tylko co `MARKET_CLOSED_INTERVAL`
  (30 min) – noc/weekend nie zużywa limitów. Nowy czas notowania → z powrotem pełne tempo (`market_reopened`).
  Dla feedów EOD (Alpha Vantage `GLOBAL_QUOTE`) „closed” znaczy po prostu „brak nowego notowania”. `POST /market-data/refresh` odpytuje też zamknięte.
- Runda = po jednym zapytaniu na symbol, jedno po drugim (odstęp `60 / *_REQUESTS_PER_MINUTE`).
  Okres rundy = `max(liczba_symboli × odstęp, POLL_MIN_INTERVAL)`, gdzie przy limicie dziennym
  `odstęp >= sekundy_do_północy_UTC / (limit_dzienny × (1 − POLL_BUDGET_RESERVE) − zużyte_dziś)` – budżet starcza do resetu,
  więc PnL ma ciągłość (Alpha Vantage, 2 symbole → runda co ~2 h).
- `RATE_LIMIT` → kolejne zapytanie po `POLL_RATE_LIMIT_BACKOFF`; inne błędy providera / normalizacji → warning i dalej.
  Brak klucza API → wątek źródła kończy się z `polling_disabled`.
- Licznik zapytań jest w pamięci – restart serwisu w ciągu dnia zeruje go (rezerwa `POLL_BUDGET_RESERVE` częściowo to łagodzi).
- `status` (thread-safe): subskrybenci per rodzaj, `rejected`, `requests_today`, limity, `round_interval`, `next_round_at`.

## Subskrypcje ([app/scheduling/subscriptions.py](app/scheduling/subscriptions.py))

- `Watchlist` (`WATCHLIST`): lista symboli z UI. Jak watchlista w blotterze – właścicielem jest przeglądarka (localStorage),
  serwis trzyma ją tylko w pamięci; frontend robi `PUT /market-data/watchlist` z całą listą po starcie i po reconnect SSE.
  Walidacja: max `MAX_WATCHLIST_SIZE`, wymagane `asset_class` + `symbol` (nazwy klas jak w tickach: `FOREX`, nie `FX`),
  wymagane `source`; niepoprawne źródło / brak klucza / nieobsługiwany symbol → `400`.
- `ActiveTradesFeed` (`TRADES`): co `ACTIVE_TRADES_INTERVAL` (30 s), dla każdego źródła
  `GET ACTIVE_TRADES_URL&market_data_source=<SOURCE>` (blotter); liczba aktywnych trade'ów per symbol = liczba subskrybentów
  (nazwy trade'ów `FX`/`BOND` mapowane na `FOREX`/`FIXED_INCOME`). Trade'y bez `market_data_source` nie są kwotowane.
  Błąd blottera → zostają poprzednie liczniki źródła (ciągłość PnL). Symbole, których źródło nie obsługuje → `trades_feed.unsupported`.

## API (port 8001, zastępuje v1 w `docker-compose.yml`)

| Metoda | Ścieżka | Odpowiedź |
|---|---|---|
| GET | `/health` | `{service, status, last_event_id, last_event_time}` |
| GET | `/providers` | `{providers: [status schedulera + healthy], trades_feed: {url, unsupported, last_refresh_at, errors}}` |
| GET | `/providers/<provider>/health` | `{provider, enabled, healthy, asset_classes: {AC: ProviderHealth}, scheduler}`; nieznany → `404` |
| GET | `/market-data/snapshot` | `{quotes: [tick]}` – ostatni tick per (źródło, asset class, symbol) |
| GET | `/market-data/quotes?symbol=&asset_class=` | `{quotes: [tick]}` ze wszystkich źródeł; brak parametru → `400`, brak kwotowania → `404` |
| GET | `/market-data/quotes/<provider>/<symbol>` | jeden tick (symbol może mieć `/`, np. `EUR/USD`); opcjonalnie `?asset_class=`, gdy symbol jest w kilku klasach (inaczej `400`); brak → `404` |
| GET | `/market-data/stream` | SSE (`data: <tick>` w formacie v1), replay ostatnich ticków, co 30 s ciszy `data: {"event_type": "HEARTBEAT", timestamp}` (event, nie komentarz – klienci wykrywają po nim zerwany strumień przy rzadkich tickach) |
| GET | `/market-data/stream/<provider>` | SSE tylko z jednego źródła; nieznane → `404` |
| POST | `/market-data/refresh[?provider=]` | *(operacyjny, UI go nie używa)* `202 {refreshing, disabled}` – event `REFRESH`: wątek źródła (jednego lub wszystkich) od razu robi rundę po **wszystkich subskrypcjach** – `WATCHLIST` i `TRADES` (symbole wyceny/PnL), także `market_closed`; asynchronicznie, bez wyników per symbol. Nieznany provider → `404`, wyłączony (brak klucza) → `400`. Kosztuje limit API (Alpha Vantage 25/dzień) |
| GET | `/curves` | `{curves: {"<curve_name>:<tenor>": CURVE_POINT}, sources: {ECB\|FRED\|NBP: {enabled, points: {"<curve_name>:<tenor>": as_of_date}, daily_at, next_round_at, health}}}` |
| GET | `/curves/<provider>` | `{curves, source}` dla `ECB` / `FRED` / `NBP`; nieznany → `404` |
| POST | `/curves/refresh` | `202 {refreshing: [...]}` – wybudza schedulery krzywych (poll w tle, publikacja tylko nowych `as_of_date`) |
| GET | `/market-data/history?limit=` | *(spoza listy, dla wykresów)* `{"SOURCE:AC:SYMBOL": [{event_id, timestamp, spot}]}` – z pamięci (`HISTORY_SIZE`) |
| GET / PUT | `/market-data/watchlist` | *(spoza listy, źródło subskrypcji UI)* `{watchlist: [{asset_class, symbol, source}]}`; ten sam symbol może być z kilku źródeł; błąd → `400 {error}` |
| POST | `/market-data/watchlist/check` | body `{asset_class, symbol, source}` – jedno zapytanie do providera teraz (czeka na globalny throttle): `200 {asset_class, symbol, source, spot, timestamp}` + tick publikowany od razu; nieznany symbol / brak ceny → `404`, tylko płatny plan → `403`, limit → `429`, inny błąd providera → `424`, złe źródło/klasa → `400` |
| POST | `/market-data/watchlist/refresh[?asset_class=]` | ręczny refresh z UI (przycisk „Refresh” w Market Data), **tylko watchlista** – symbole `TRADES` spoza watchlisty odświeża `/market-data/refresh`: po jednym zapytaniu (synchronicznie, przez throttle) na każdy instrument watchlisty (opcjonalnie jednej klasy) → `{results: [{asset_class, symbol, source, status: UPDATED \| UNCHANGED \| ERROR, timestamp?, spot?, error?}]}`; tick publikowany tylko przy nowszym czasie notowania (`UNCHANGED` = dostawca nie ma nowszego), zapytanie liczy się do `requests_today` |

- Konsumenci SSE (pricing, trade-generation) mają `STREAM_URL=.../market-data/stream`. Pricing wycenia trade z ticka
  `(trade.market_data_source, symbol)`; trade-generation używa tylko ticków `GENERATED` (symulator v1 jako backup).

- Persystencja ([app/persistence/repositories.py](app/persistence/repositories.py), `MarketDataRepository`): każdy tick
  trafia do bufora (`TICK_BUFFER_SIZE`, przy awarii DB najstarsze wypadają), wątek `db-push` co `DB_PUSH_INTERVAL` (10 s)
  zapisuje go do `MarketDataSpotPrices` + `MarketDataSnapshots` (te same tabele co v1, `source` = dostawca); błąd → `DB_PUSH_ERROR`
  i ticki wracają do bufora; finalny zapis przy shutdown.
- Ciągłość po restarcie: `event_id` = `max(event_id)` z `MarketDataSpotPrices`/`MarketDataCurves` (v1 i v2) + 1, dalej +1 na tick.
  Ostatnie `HISTORY_SIZE` ticków per (źródło, asset class, symbol) źródeł v2 jest wczytywane z DB (`SseHub.restore`) – replay
  w `/market-data/stream` daje pricingowi ceny od razu, bez czekania na kolejny poll (Alpha Vantage: nawet ~2 h).
- Jeszcze brak (v1 to miał): symulowane `ACME`/`GOVT`/`OIL`/`S&P500` oraz krzywe `USD_YIELD`/`USD_DISCOUNT` w formacie v1 –
  wycena obligacji, opcji, FX i IRS w pricing nie działa, dopóki v2 tego nie dostarczy (krzywe v2 mają inne nazwy, niżej).

## Krzywe i stopy referencyjne – podejście punktowe (ECB, FRED, NBP)

- Polling: `CurvePollingScheduler` w [app/scheduling/polling_scheduler.py](app/scheduling/polling_scheduler.py) – wątek
  `curves-<source>` per źródło (`ECBCurveScheduler`, `FREDCurveScheduler`, `NBPCurveScheduler`, baza
  `CurveSourceScheduler`: `REQUESTS` = (provider, symbole)). Każdy tenor/stopa jest pobierany i normalizowany
  osobno (błąd jednego tenoru nie blokuje pozostałych). Runda po starcie, raz dziennie o `CURVE_POLL_TIME`
  (domyślnie `08:00` w strefie `CURVE_POLL_TIMEZONE` = `Europe/Warsaw`) i na `POST /curves/refresh`.
- Punkt jest publikowany (SSE + `MarketDataCurves`) tylko, gdy zmienił się jego `as_of_date`; po restarcie
  ostatnie punkty per `(curve_name, tenor)` wracają z DB (`latest_curves`) do replay i do deduplikacji (`seed`).
- Normalizacja: [app/normalization/curve_normalizer.py](app/normalization/curve_normalizer.py) (`ECBCurveNormalizer`,
  `FREDCurveNormalizer`, `NBPCurveNormalizer`). `normalize(payload, provider, symbol)` zwraca `MarketDataCurvePoint`
  ([app/normalization/market_data_models.py](app/normalization/market_data_models.py)); `SseHub.publish_curve` nadaje
  `event_id` + `received_at` i serializuje do eventu `CURVE_POINT` przez `to_dict()`.
- Providerzy krzywych i stóp mają `DATA_TYPE` zamiast `ASSET_CLASS`; status `health` grupuje ich według `YIELD_CURVE` i `SHORT_RATE`.
- Bez `FRED_API_KEY` scheduler `FRED` jest wyłączony.

| `curve_name` | `currency` | `provider` | `tenor` | Źródło |
|---|---|---|---|---|
| `USD_TREASURY` | `USD` | `FRED` | `1M`, `3M`, `6M`, `1Y`, `2Y`, `3Y`, `5Y`, `7Y`, `10Y`, `20Y`, `30Y` | FRED `DGS*` (par yields CMT, 1 zapytanie = 1 tenor) |
| `USD_SOFR` | `USD` | `FRED` | `1D` | FRED `SOFR` (overnight RFR USD, NY Fed) |
| `EUR_YIELD` | `EUR` | `ECB` | `3M`, `6M`, `1Y`, `2Y`, `3Y`, `5Y`, `7Y`, `10Y`, `20Y`, `30Y` | ECB `YC` `SR_<tenor>` (stopy zero, 1 zapytanie = 1 tenor) |
| `EUR_ESTR` | `EUR` | `ECB` | `1D` | ECB `EST` (€STR) |
| `PLN_REFERENCE_RATE` | `PLN` | `NBP` | `1D` | NBP `stopy_procentowe.xml` (stopa referencyjna NBP) |

Event `CURVE_POINT`: `{event_type: "CURVE_POINT", event_id, provider, curve_name, currency, tenor, rate, as_of_date, received_at, raw_payload}`.
Zapis do istniejącej tabeli `MarketDataCurves` (bez migracji, pełna kompatybilność z v1): `curve_type = "CURVE_POINT"`,
`tenors = [tenor]`, `rates = [rate]`, `event_time = received_at`, `raw_payload = cały event`.

## Providerzy danych referencyjnych / krzywych (NBP, ECB, FRED)

Dane dzienne (nie cena transakcyjna) do `MarketDataCurves`. Stopy i punkty krzywych ECB/FRED/NBP pollują schedulery
krzywych (sekcja wyżej); pozostałe klasy (`request(symbol)` → surowy payload, ten sam `BaseProvider`, globalny throttle) nie są podpięte.
Wyjątki: `NBPForexProvider` (źródło `NBP`, tylko `FOREX` `XXX/PLN`) oraz `ECBForexProvider` (źródło `ECB`, tylko `FOREX` `EUR/XXX`)
są podpięte w `PollingScheduler` (watchlista Market Data, bez klucza – `enabled` sprawdza klucz tylko gdy `REQUIRES_API_KEY`);
HTTP 404 (NBP „Brak danych”, ECB „No results found”) → `NO_DATA`.
Kursy referencyjne zmieniają się raz na dzień roboczy, więc symbol szybko przechodzi w `market_closed` (sprawdzany co 30 min).

| Klasa | Klasyfikacja | Symbol | Endpoint |
|---|---|---|---|
| `NBPForexProvider` / `NBPForexBidAskProvider` | `ASSET_CLASS: FOREX` | `XXX/PLN` | `/exchangerates/rates/A\|C/{code}/last/1/` (mid / bid-ask) |
| `NBPForexTableProvider` | `DATA_TYPE: FOREX_TABLE` | `A` / `B` / `C` | `/exchangerates/tables/{t}/` – wszystkie pary PLN jednym zapytaniem |
| `NBPReferenceRateProvider` | `DATA_TYPE: SHORT_RATE` | `REFERENCE_RATE` | `https://static.nbp.pl/dane/stopy/stopy_procentowe.xml` (XML, poza api.nbp.pl) → `{rate, effective_date, publication_date}`, `rate` dziesiętnie (3,75% → `0.0375`) |
| `ECBForexProvider` | `ASSET_CLASS: FOREX` | `EUR/XXX` | `EXR/D.XXX.EUR.SP00.A` |
| `ECBYieldCurveProvider` | `DATA_TYPE: YIELD_CURVE` | tenor (`3M` … `30Y`) | `YC/B.U2.EUR.4F.G_N_C.SV_C_YM.SR_<tenor>` – punkt krzywej spot / zero-coupon (Svensson) |
| `ECBShortRateProvider` | `DATA_TYPE: SHORT_RATE` | `ESTR` | `EST/B.EU000A2X2A25.WT` |
| `FREDTreasuryYieldProvider` | `DATA_TYPE: YIELD_CURVE` | `DGS1MO` … `DGS30` (`SERIES` tenor → seria) | `/series/observations` – par yields CMT w %, 1 seria = 1 zapytanie |
| `FREDShortRateProvider` | `DATA_TYPE: SHORT_RATE` | `SOFR`, `EFFR` | `/series/observations` – overnight short rates USD w % (w schedulerze: `SOFR`) |

- NBP i ECB bez klucza; FRED wymaga `FRED_API_KEY` (env / `.env`, przekazywany w compose). FRED zwraca `value = "."` dla dni bez notowania (`limit=5`, najnowsze pierwsze).
