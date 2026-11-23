// What a knowledge version gained and lost against the one before it, read only, through the Refine data provider.
// Only a version after the first has something to compare; 404 and 403 are told apart so the panel can say which.
import { useCustom } from '@refinedev/core'
import type { KnowledgeDiff } from '@/contracts'

const code = (e: unknown): number | undefined => (e as { statusCode?: number } | null | undefined)?.statusCode
export const isDiffForbidden = (e: unknown): boolean => code(e) === 403
export const isDiffGone = (e: unknown): boolean => code(e) === 404

export function useKnowledgeDiff(versionId: string | undefined, version: number | undefined) {
  const { query } = useCustom<KnowledgeDiff>({
    url: 'knowledge-diff', method: 'get', config: { query: { versionId } },
    queryOptions: { enabled: !!versionId && (version ?? 0) > 1, retry: false },
  })
  return { data: query.data?.data, error: query.error, isLoading: query.isLoading, refetch: query.refetch }
}
