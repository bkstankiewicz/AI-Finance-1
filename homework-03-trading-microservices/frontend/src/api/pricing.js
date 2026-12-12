import { getJson } from './http.js'

const BASE = '/api/pricing'

export const getTradeValuations = (tradeId, limit = 20) =>
  getJson(`${BASE}/valuations/${encodeURIComponent(tradeId)}?limit=${limit}`).then((res) => res.valuations)

// Newest persisted valuation (pushed to DB in batches, so it can lag the stream by a few seconds)
export const getLatestValuation = () => getJson(`${BASE}/valuations?limit=1`).then((res) => res.valuations[0] ?? null)

export const openValuationStream = () => new EventSource(`${BASE}/valuation-stream`)

// { benchmark_symbol, book_metrics: [{ book_id, alpha, beta, observations, updated_at }] }
export const getBookMetrics = () => getJson(`${BASE}/book-metrics`)

// ~3x the 30 s HEARTBEAT of /valuation-stream: the connection is alive even when no trade is revalued
export const VALUATION_STREAM_STALE_AFTER_MS = 90_000

// Lower bound of a valuation's max age (~3x v1 TICK_INTERVAL); per source it grows with its polling round, see useValuationStaleness
export const MIN_VALUATION_STALE_AFTER_MS = 30_000
