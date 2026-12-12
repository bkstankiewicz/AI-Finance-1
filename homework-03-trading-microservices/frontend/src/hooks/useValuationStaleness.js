import { useCallback } from 'react'
import { getProviders } from '../api/marketData.js'
import { MIN_VALUATION_STALE_AFTER_MS } from '../api/pricing.js'
import usePolling from './usePolling.js'

const PROVIDERS_POLL_MS = 30_000 // round intervals follow the daily API budget, they change slowly
const ROUNDS_BEFORE_STALE = 3

// staleAfterMs(source): a trade is revalued only when its source delivers a new tick, i.e. once per polling round
// of that source (seconds for Finnhub, up to ~2 h for Alpha Vantage); unknown sources (GENERATED, v1) use the minimum
export default function useValuationStaleness() {
  const providers = usePolling(getProviders, PROVIDERS_POLL_MS)
  const data = providers.data

  return useCallback(
    (source) => {
      const roundSeconds = data?.find((provider) => provider.source === source)?.round_interval
      return Math.max(MIN_VALUATION_STALE_AFTER_MS, ROUNDS_BEFORE_STALE * (roundSeconds ?? 0) * 1000)
    },
    [data],
  )
}
