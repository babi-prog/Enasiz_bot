import { useCallback, useEffect, useId, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react'
import { Check, Info, RefreshCw, X } from 'lucide-react'
import { dictionary } from '../locales/dictionary'
import {
  adminCreateMarket,
  adminResolveMarket,
  ApiRequestError,
  describeApiError,
  fetchMarkets,
  verifyAdminKey,
  type AdminResolution,
} from '../lib/api'
import { cn, haptic } from '../lib/utils'
import type { ApiMarket, Lang } from '../types/market'

interface AdminPanelProps {
  lang: Lang
  onClose: () => void
  onChanged?: () => void
}

interface PendingResolve {
  market: ApiMarket
  resolution: AdminResolution
}

const FIELD_CLASS =
  'min-h-12 w-full min-w-0 rounded-control border border-line-strong bg-well px-3.5 text-[14px] font-semibold text-ink outline-none transition-colors placeholder:text-ink-3 focus:border-gold focus:ring-2 focus:ring-gold'

const LABEL_CLASS = 'text-[12px] font-bold text-ink-2'

export function AdminPanel({ lang, onClose, onChanged }: AdminPanelProps) {
  const t = dictionary[lang]
  const rawId = useId().replace(/:/g, '')
  const titleId = `admin-title-${rawId}`
  const dialogRef = useRef<HTMLDivElement>(null)
  const closeButtonRef = useRef<HTMLButtonElement>(null)
  const onCloseRef = useRef(onClose)

  // Admin key lives only in this component's React state (memory) while the
  // panel is open. It is never written to storage, logged, or put in a URL.
  const [adminKey, setAdminKey] = useState<string | null>(null)
  const [keyInput, setKeyInput] = useState('')
  const [verifying, setVerifying] = useState(false)
  const [gateError, setGateError] = useState<string | null>(null)

  const [markets, setMarkets] = useState<ApiMarket[] | null>(null)
  const [marketsLoading, setMarketsLoading] = useState(false)
  const [marketsError, setMarketsError] = useState<string | null>(null)

  const [question, setQuestion] = useState('')
  const [resolutionSource, setResolutionSource] = useState('')
  const [fallbackSource, setFallbackSource] = useState('')
  const [resolveDate, setResolveDate] = useState('')
  const [creating, setCreating] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [createSuccess, setCreateSuccess] = useState(false)

  const [pending, setPending] = useState<PendingResolve | null>(null)
  const [resolving, setResolving] = useState(false)
  const [resolveError, setResolveError] = useState<string | null>(null)
  const [resolveSuccess, setResolveSuccess] = useState(false)

  useEffect(() => {
    onCloseRef.current = onClose
  }, [onClose])

  useEffect(() => {
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    closeButtonRef.current?.focus()
    return () => {
      if (opener && opener !== document.body && document.contains(opener)) {
        opener.focus()
      }
    }
  }, [])

  useEffect(() => {
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      document.body.style.overflow = previousOverflow
    }
  }, [])

  const loadMarkets = useCallback(async () => {
    setMarketsLoading(true)
    setMarketsError(null)
    try {
      const list = await fetchMarkets()
      setMarkets(list)
    } catch (error) {
      setMarketsError(describeApiError(error))
    } finally {
      setMarketsLoading(false)
    }
  }, [])

  function lockPanel() {
    setAdminKey(null)
    setMarkets(null)
    setPending(null)
    setResolving(false)
    setGateError(t.adminInvalidKey)
  }

  function handleAdminError(error: unknown, setError: (message: string) => void) {
    if (error instanceof ApiRequestError && (error.status === 401 || error.status === 403)) {
      haptic('error')
      lockPanel()
      return
    }
    haptic('error')
    setError(describeApiError(error))
  }

  async function handleUnlock() {
    if (verifying) return
    if (!keyInput) {
      setGateError(t.adminKeyRequired)
      return
    }
    haptic('select')
    setVerifying(true)
    setGateError(null)
    try {
      await verifyAdminKey(keyInput)
      setAdminKey(keyInput)
      setKeyInput('')
      setGateError(null)
      void loadMarkets()
    } catch (error) {
      if (error instanceof ApiRequestError && (error.status === 401 || error.status === 403)) {
        setGateError(t.adminInvalidKey)
      } else {
        setGateError(describeApiError(error))
      }
      haptic('error')
    } finally {
      setVerifying(false)
    }
  }

  async function handleCreate() {
    if (creating || adminKey === null) return
    const nextQuestion = question.trim()
    const nextResolution = resolutionSource.trim()
    const nextFallback = fallbackSource.trim()
    setCreateError(null)
    setCreateSuccess(false)
    if (!nextQuestion || !nextResolution || !nextFallback) {
      setCreateError(t.adminFieldsRequired)
      return
    }
    haptic('select')
    setCreating(true)
    try {
      await adminCreateMarket(adminKey, {
        question: nextQuestion,
        resolution_source: nextResolution,
        fallback_source: nextFallback,
        resolve_at: resolveDate ? `${resolveDate}T23:59:59Z` : null,
      })
      setQuestion('')
      setResolutionSource('')
      setFallbackSource('')
      setResolveDate('')
      setCreateSuccess(true)
      haptic('success')
      await loadMarkets()
      onChanged?.()
    } catch (error) {
      handleAdminError(error, setCreateError)
    } finally {
      setCreating(false)
    }
  }

  async function handleConfirmResolve() {
    if (resolving || adminKey === null || !pending) return
    haptic('select')
    setResolving(true)
    setResolveError(null)
    try {
      await adminResolveMarket(adminKey, pending.market.id, pending.resolution)
      setPending(null)
      setResolveSuccess(true)
      haptic('success')
      await loadMarkets()
      onChanged?.()
    } catch (error) {
      handleAdminError(error, setResolveError)
    } finally {
      setResolving(false)
    }
  }

  function handleKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      onClose()
    }
  }

  const totalCount = markets?.length ?? 0
  const openMarkets = (markets ?? []).filter((market) => market.status === 'OPEN')
  const resolutionLabel = (resolution: AdminResolution) =>
    resolution === 'YES' ? t.yes : resolution === 'NO' ? t.no : t.adminVoid

  const choiceButton = (resolution: AdminResolution, activeClass: string) => {
    if (!pending) return null
    return (
      <button
        type="button"
        onClick={() => setPending({ ...pending, resolution })}
        disabled={resolving}
        aria-pressed={pending.resolution === resolution}
        className={cn(
          'min-h-11 rounded-control border px-2 font-display text-[12px] font-bold transition-all duration-150 disabled:opacity-60',
          pending.resolution === resolution
            ? activeClass
            : 'border-line bg-card text-ink-2 hover:border-line-strong',
        )}
      >
        {resolutionLabel(resolution)}
      </button>
    )
  }

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center">
      <div aria-hidden="true" onClick={onClose} className="absolute inset-0 bg-scrim" />

      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        onKeyDown={handleKeyDown}
        className="relative z-10 flex max-h-[92dvh] w-full max-w-[480px] flex-col overflow-hidden rounded-t-sheet border-t border-line bg-sheet text-ink shadow-card outline-none"
      >
        <div className="flex shrink-0 items-center justify-between gap-3 border-b border-line px-5 py-4">
          <h2 id={titleId} className="min-w-0 font-display text-[19px] font-semibold leading-snug text-ink">
            {t.adminTitle}
          </h2>
          <button
            ref={closeButtonRef}
            type="button"
            onClick={onClose}
            aria-label={t.close}
            className="-mr-2 grid h-11 w-11 shrink-0 place-items-center rounded-full text-ink-2 transition-colors hover:bg-inset hover:text-ink"
          >
            <X aria-hidden="true" className="h-5 w-5" strokeWidth={2.2} />
          </button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 pb-5 pt-4">
          {adminKey === null ? (
            <div>
              <p className="flex items-start gap-2 rounded-card border border-line bg-inset px-3.5 py-3 text-[12px] font-semibold leading-relaxed text-ink-2">
                <Info aria-hidden="true" className="mt-0.5 h-3.5 w-3.5 shrink-0 text-gold" strokeWidth={2.2} />
                {t.adminLocked}
              </p>
              <label htmlFor={`admin-key-${rawId}`} className={cn('mt-4 block', LABEL_CLASS)}>
                {t.adminKeyLabel}
              </label>
              <input
                id={`admin-key-${rawId}`}
                type="password"
                autoComplete="off"
                autoCapitalize="none"
                spellCheck={false}
                enterKeyHint="go"
                value={keyInput}
                onChange={(event) => {
                  setKeyInput(event.target.value)
                  setGateError(null)
                }}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') {
                    event.preventDefault()
                    void handleUnlock()
                  }
                }}
                placeholder={t.adminKeyPlaceholder}
                className={cn('mt-1.5', FIELD_CLASS)}
              />
              {gateError && (
                <p
                  role="alert"
                  className="mt-3 break-words rounded-control border border-error bg-error-soft px-3 py-2 text-[12px] font-semibold text-ink"
                >
                  {gateError}
                </p>
              )}
              <button
                type="button"
                onClick={() => {
                  void handleUnlock()
                }}
                disabled={verifying}
                className="mt-4 flex min-h-11 w-full items-center justify-center gap-2 rounded-control bg-gold px-4 font-display text-[14px] font-bold text-on-gold shadow-glow-gold transition duration-150 active:bg-gold-press disabled:cursor-not-allowed disabled:bg-inset disabled:text-ink-3 disabled:shadow-none"
              >
                {verifying ? t.adminChecking : t.adminUnlock}
              </button>
            </div>
          ) : (
            <div>
              <div className="grid grid-cols-2 gap-2">
                <div className="rounded-card border border-line bg-inset px-3 py-2.5">
                  <div className="text-[11px] font-bold text-ink-2">{t.adminStatsTotal}</div>
                  <div className="mt-1 font-display text-[22px] font-bold leading-none text-gold tabular-nums">
                    {markets === null ? '—' : totalCount}
                  </div>
                </div>
                <div className="rounded-card border border-line bg-inset px-3 py-2.5">
                  <div className="text-[11px] font-bold text-ink-2">{t.adminStatsOpen}</div>
                  <div className="mt-1 font-display text-[22px] font-bold leading-none text-success tabular-nums">
                    {markets === null ? '—' : openMarkets.length}
                  </div>
                </div>
              </div>

              <section className="mt-4 rounded-card border border-line bg-card p-3.5">
                <h3 className="font-display text-[15px] font-semibold text-ink">{t.adminCreateTitle}</h3>
                <label htmlFor={`admin-q-${rawId}`} className={cn('mt-3 block', LABEL_CLASS)}>
                  {t.adminQuestion}
                </label>
                <textarea
                  id={`admin-q-${rawId}`}
                  rows={2}
                  value={question}
                  onChange={(event) => {
                    setQuestion(event.target.value)
                    setCreateSuccess(false)
                  }}
                  className={cn('mt-1.5 resize-y py-2.5', FIELD_CLASS)}
                />
                <label htmlFor={`admin-rs-${rawId}`} className={cn('mt-3 block', LABEL_CLASS)}>
                  {t.adminResolutionSource}
                </label>
                <input
                  id={`admin-rs-${rawId}`}
                  type="text"
                  value={resolutionSource}
                  onChange={(event) => {
                    setResolutionSource(event.target.value)
                    setCreateSuccess(false)
                  }}
                  className={cn('mt-1.5', FIELD_CLASS)}
                />
                <label htmlFor={`admin-fs-${rawId}`} className={cn('mt-3 block', LABEL_CLASS)}>
                  {t.adminFallbackSource}
                </label>
                <input
                  id={`admin-fs-${rawId}`}
                  type="text"
                  value={fallbackSource}
                  onChange={(event) => {
                    setFallbackSource(event.target.value)
                    setCreateSuccess(false)
                  }}
                  className={cn('mt-1.5', FIELD_CLASS)}
                />
                <label htmlFor={`admin-date-${rawId}`} className={cn('mt-3 block', LABEL_CLASS)}>
                  {t.adminResolveAt}
                </label>
                <input
                  id={`admin-date-${rawId}`}
                  type="date"
                  value={resolveDate}
                  onChange={(event) => {
                    setResolveDate(event.target.value)
                    setCreateSuccess(false)
                  }}
                  className={cn('mt-1.5', FIELD_CLASS)}
                />

                {createError && (
                  <p
                    role="alert"
                    className="mt-3 break-words rounded-control border border-error bg-error-soft px-3 py-2 text-[12px] font-semibold text-ink"
                  >
                    {t.adminCreateError}: {createError}
                  </p>
                )}
                {createSuccess && (
                  <p
                    role="status"
                    className="mt-3 flex items-center gap-1.5 rounded-control border border-success bg-success-soft px-3 py-2 text-[12px] font-semibold text-ink"
                  >
                    <Check aria-hidden="true" className="h-3.5 w-3.5 shrink-0 text-success" strokeWidth={2.6} />
                    {t.adminCreated}
                  </p>
                )}

                <button
                  type="button"
                  onClick={() => {
                    void handleCreate()
                  }}
                  disabled={creating}
                  className="mt-3.5 flex min-h-11 w-full items-center justify-center gap-2 rounded-control bg-gold px-4 font-display text-[14px] font-bold text-on-gold shadow-glow-gold transition duration-150 active:bg-gold-press disabled:cursor-not-allowed disabled:bg-inset disabled:text-ink-3 disabled:shadow-none"
                >
                  {creating ? t.adminCreating : t.adminCreate}
                </button>
              </section>

              <section className="mt-4">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="min-w-0 font-display text-[15px] font-semibold text-ink">
                    {t.adminResolveTitle}
                  </h3>
                  <button
                    type="button"
                    onClick={() => {
                      setResolveSuccess(false)
                      void loadMarkets()
                    }}
                    disabled={marketsLoading}
                    className="inline-flex min-h-9 shrink-0 items-center gap-1.5 rounded-control border border-line bg-card px-3 font-display text-[12px] font-bold text-gold transition-colors hover:border-gold disabled:opacity-60"
                  >
                    <RefreshCw
                      aria-hidden="true"
                      className={cn('h-3.5 w-3.5', marketsLoading && 'animate-spin')}
                      strokeWidth={2.2}
                    />
                    {t.adminRefresh}
                  </button>
                </div>

                {resolveSuccess && !pending && (
                  <p
                    role="status"
                    className="mt-3 flex items-center gap-1.5 rounded-control border border-success bg-success-soft px-3 py-2 text-[12px] font-semibold text-ink"
                  >
                    <Check aria-hidden="true" className="h-3.5 w-3.5 shrink-0 text-success" strokeWidth={2.6} />
                    {t.adminResolved}
                  </p>
                )}

                {pending ? (
                  <div className="mt-3 rounded-card border border-warning bg-warning-soft p-3.5">
                    <p className="break-words font-display text-[14px] font-semibold leading-snug text-ink">
                      {pending.market.question}
                    </p>
                    <p className="mt-2 font-display text-[13px] font-bold text-ink">
                      {t.adminResolveConfirmIntro.replace('{result}', resolutionLabel(pending.resolution))}
                    </p>
                    <div className="mt-3 grid grid-cols-3 gap-2">
                      {choiceButton('YES', 'border-yes bg-yes text-on-yes')}
                      {choiceButton('NO', 'border-no bg-no text-on-no')}
                      {choiceButton('VOID', 'border-gold bg-gold-soft text-gold')}
                    </div>
                    <p className="mt-3 rounded-control border border-warning bg-card px-3 py-2 text-[12px] font-semibold leading-relaxed text-ink">
                      {t.adminResolvePayoutNote}
                    </p>
                    {resolveError && (
                      <p
                        role="alert"
                        className="mt-3 break-words rounded-control border border-error bg-error-soft px-3 py-2 text-[12px] font-semibold text-ink"
                      >
                        {t.adminResolveError}: {resolveError}
                      </p>
                    )}
                    <div className="mt-3 grid grid-cols-2 gap-2">
                      <button
                        type="button"
                        onClick={() => {
                          if (resolving) return
                          setPending(null)
                          setResolveError(null)
                        }}
                        disabled={resolving}
                        className="min-h-11 rounded-control border border-line bg-card px-3 font-display text-[13px] font-bold text-ink-2 transition-colors hover:border-line-strong disabled:opacity-60"
                      >
                        {t.adminCancel}
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          void handleConfirmResolve()
                        }}
                        disabled={resolving}
                        className="min-h-11 rounded-control bg-gold px-3 font-display text-[13px] font-bold text-on-gold shadow-glow-gold transition duration-150 active:bg-gold-press disabled:cursor-not-allowed disabled:bg-inset disabled:text-ink-3 disabled:shadow-none"
                      >
                        {resolving ? t.adminResolving : t.adminConfirmResolve}
                      </button>
                    </div>
                  </div>
                ) : marketsLoading && markets === null ? (
                  <p className="mt-3 rounded-card border border-line bg-card px-3.5 py-4 text-center text-[12px] font-semibold text-ink-2">
                    {t.adminLoadingMarkets}
                  </p>
                ) : marketsError ? (
                  <p
                    role="alert"
                    className="mt-3 break-words rounded-control border border-error bg-error-soft px-3 py-2 text-[12px] font-semibold text-ink"
                  >
                    {t.adminMarketsError} {marketsError}
                  </p>
                ) : openMarkets.length === 0 ? (
                  <p className="mt-3 rounded-card border border-dashed border-line-strong bg-card px-3.5 py-4 text-center text-[12px] font-semibold text-ink-2">
                    {t.adminNoOpenMarkets}
                  </p>
                ) : (
                  <ul className="mt-3 space-y-3">
                    {openMarkets.map((market) => (
                      <li key={market.id} className="rounded-card border border-line bg-card p-3.5">
                        <p className="break-words font-display text-[14px] font-semibold leading-snug text-ink">
                          {market.question}
                        </p>
                        <div className="mt-2.5 grid grid-cols-3 gap-2">
                          <button
                            type="button"
                            onClick={() => {
                              setResolveError(null)
                              setResolveSuccess(false)
                              setPending({ market, resolution: 'YES' })
                            }}
                            className="min-h-11 rounded-control border border-yes bg-yes-soft px-2 font-display text-[13px] font-bold text-yes transition-colors active:bg-yes-press active:text-on-yes"
                          >
                            {t.yes}
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              setResolveError(null)
                              setResolveSuccess(false)
                              setPending({ market, resolution: 'NO' })
                            }}
                            className="min-h-11 rounded-control border border-no bg-no-soft px-2 font-display text-[13px] font-bold text-no transition-colors active:bg-no-press active:text-on-no"
                          >
                            {t.no}
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              setResolveError(null)
                              setResolveSuccess(false)
                              setPending({ market, resolution: 'VOID' })
                            }}
                            className="min-h-11 rounded-control border border-gold bg-gold-soft px-2 font-display text-[13px] font-bold text-gold transition-colors hover:border-gold active:bg-pressed"
                          >
                            {t.adminVoid}
                          </button>
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
