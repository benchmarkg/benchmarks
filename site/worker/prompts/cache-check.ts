// site/worker/prompts/cache-check.ts -- P6-S3-T02 (11 S5 "Caching"). "Verify at runtime with
// usage.cache_read_input_tokens, never by assumption."
//
// A call that sends facet-query.system.ts's SYSTEM either reads the cached prefix (cache_read_input_tokens covers it),
// writes it (cache_creation_input_tokens covers it: the first call in five minutes), or does neither. Neither means the
// prefix was not cached at all -- below the model's minimum, or a silent invalidator moved the breakpoint -- and the
// API reports no error for it: the call simply bills every prefix token at the full input price.
// scripts/check_cached_prefix_tokens.py keeps the prefix above the minimum at build time; this is the same question
// asked of every response. /api/facet-query (P6-S3-T03) logs every verdict that is not 'read' or 'write' and counts
// them, so a prefix that stopped caching shows up on the first call rather than on the invoice.

/** The usage fields of a Messages API response this reads; the API may add others. */
export interface CacheUsage {
  input_tokens: number;
  cache_creation_input_tokens?: number | null;
  cache_read_input_tokens?: number | null;
}

export type CacheVerdict = 'read' | 'write' | 'uncached';

export interface CacheReport {
  verdict: CacheVerdict;
  /** Prefix tokens the cache served or stored on this call. */
  cachedTokens: number;
  /** Set when the verdict is 'uncached': what to log. */
  problem: string | null;
}

/** What one response's usage says about the cached prefix. `minPrefixTokens` is the size the prefix is held to
 *  (MIN_PREFIX_TOKENS): a read or a write smaller than it did not cover the prefix, which is reported too. */
export function cacheReport(usage: CacheUsage, minPrefixTokens: number): CacheReport {
  const read = usage.cache_read_input_tokens ?? 0;
  const written = usage.cache_creation_input_tokens ?? 0;
  if (read >= minPrefixTokens) return { verdict: 'read', cachedTokens: read, problem: null };
  if (written >= minPrefixTokens) return { verdict: 'write', cachedTokens: written, problem: null };
  const cached = read + written;
  return {
    verdict: 'uncached',
    cachedTokens: cached,
    problem: cached === 0
      ? `the prefix was neither read from nor written to the cache (input_tokens ${usage.input_tokens}): it is ` +
        'below the model\'s minimum cacheable length, or something before the breakpoint changed'
      : `only ${cached} prefix tokens were cached, fewer than ${minPrefixTokens}: the breakpoint is not where ` +
        'facet-query.system.ts puts it',
  };
}
