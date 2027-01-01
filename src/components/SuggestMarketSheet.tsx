import { useEffect, useId, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react'
import { Check, Lightbulb, X } from 'lucide-react'
import { dictionary } from '../locales/dictionary'
import { ApiRequestError, createSuggestion, describeApiError } from '../lib/api'
import { cn, haptic } from '../lib/utils'
import type { Lang } from '../types/market'

interface SuggestMarketSheetProps {
  lang: Lang
  onClose: () => void
}

const FIELD_CLASS =
  'min-h-12 w-full min-w-0 rounded-control border border-line-strong bg-well px-3.5 text-[14px] font-semibold text-ink outline-none transition-colors placeholder:text-ink-3 focus:border-gold focus:ring-2 focus:ring-gold'

const LABEL_CLASS = 'text-[12px] font-bold text-ink-2'

const MAX_QUESTION_CHARS = 200

export function SuggestMarketSheet({ lang, onClose }: SuggestMarketSheetProps) {
  const t = dictionary[lang]
  const rawId = useId().replace(/:/g, '')
  const titleId = `suggest-title-${rawId}`
  const dialogRef = useRef<HTMLDivElement>(null)
  const closeButtonRef = useRef<HTMLButtonElement>(null)

  const [question, setQuestion] = useState('')
  const [sourceHint, setSourceHint] = useState('')
  const [resolveDate, setResolveDate] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [success, setSuccess] = useState(false)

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

  function handleClose() {
    if (submitting) return
    onClose()
  }

  function handleKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      handleClose()
    }
  }

  async function handleSubmit() {
    if (submitting) return
    const trimmedQuestion = question.trim()
    if (!trimmedQuestion) {
      haptic('error')
      setError(t.suggestQuestionRequired)
      return
    }
    if (trimmedQuestion.length > MAX_QUESTION_CHARS) {
      haptic('error')
      setError(t.suggestQuestionTooLong)
      return
    }
    let resolveAt: string | null = null
    if (resolveDate) {
      const timestamp = `${resolveDate}T23:59:59Z`
      const parsed = Date.parse(timestamp)
      if (!Number.isFinite(parsed) || parsed <= Date.now()) {
        haptic('error')
        setError(t.suggestDatePast)
        return
      }
      resolveAt = timestamp
    }

    haptic('select')
    setSubmitting(true)
    setError(null)
    try {
      await createSuggestion({
        question: trimmedQuestion,
        resolution_source_hint: sourceHint.trim() || null,
        resolve_at: resolveAt,
      })
      setSuccess(true)
      haptic('success')
    } catch (caught) {
      haptic('error')
      if (caught instanceof ApiRequestError && caught.status === 429) {
        setError(t.suggestRateLimited)
      } else {
        setError(`${t.suggestError}: ${describeApiError(caught)}`)
      }
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center">
      <div aria-hidden="true" onClick={handleClose} className="absolute inset-0 bg-scrim" />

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
          <h2
            id={titleId}
            className="min-w-0 font-display text-[19px] font-semibold leading-snug text-ink"
          >
            {t.suggestTitle}
          </h2>
          <button
            ref={closeButtonRef}
            type="button"
            onClick={handleClose}
            disabled={submitting}
            aria-label={t.close}
            className="-mr-2 grid h-11 w-11 shrink-0 place-items-center rounded-full text-ink-2 transition-colors hover:bg-inset hover:text-ink disabled:opacity-60"
          >
            <X aria-hidden="true" className="h-5 w-5" strokeWidth={2.2} />
          </button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 pb-5 pt-4">
          {success ? (
            <div role="status" className="py-6 text-center">
              <div
                aria-hidden="true"
                className="mx-auto grid h-14 w-14 place-items-center rounded-full border border-success bg-success-soft text-success"
              >
                <Check className="h-6 w-6" strokeWidth={2.8} />
              </div>
              <h3 className="mt-4 font-display text-[19px] font-semibold leading-snug text-ink">
                {t.suggestSuccessTitle}
              </h3>
              <p className="mt-2 text-[13px] font-medium leading-relaxed text-ink-2">
                {t.suggestSuccessBody}
              </p>
              <button
                type="button"
                onClick={onClose}
                className="mt-5 flex min-h-11 w-full items-center justify-center rounded-control bg-gold px-4 font-display text-[14px] font-bold text-on-gold shadow-glow-gold transition duration-150 active:bg-gold-press"
              >
                {t.suggestDone}
              </button>
            </div>
          ) : (
            <form
              onSubmit={(event) => {
                event.preventDefault()
                void handleSubmit()
              }}
            >
              <div className="flex items-start gap-2.5 rounded-card border border-line bg-inset px-3.5 py-3">
                <span
                  aria-hidden="true"
                  className="grid h-8 w-8 shrink-0 place-items-center rounded-control border border-gold bg-gold-soft text-gold"
                >
                  <Lightbulb className="h-4 w-4" strokeWidth={2.2} />
                </span>
                <p className="min-w-0 flex-1 text-[12px] font-semibold leading-relaxed text-ink-2">
                  {t.suggestIntro}
                </p>
              </div>

              <div className="mt-4 flex items-baseline justify-between gap-2">
                <label htmlFor={`suggest-q-${rawId}`} className={LABEL_CLASS}>
                  {t.suggestQuestion}
                </label>
                <span
                  className={cn(
                    'text-[11px] font-bold tabular-nums',
                    question.length > MAX_QUESTION_CHARS ? 'text-error' : 'text-ink-3',
                  )}
                >
                  {question.length}/{MAX_QUESTION_CHARS}
                </span>
              </div>
              <textarea
                id={`suggest-q-${rawId}`}
                rows={3}
                maxLength={MAX_QUESTION_CHARS}
                value={question}
                onChange={(event) => {
                  setQuestion(event.target.value)
                  setError(null)
                }}
                placeholder={t.suggestQuestionPlaceholder}
                className={cn('mt-1.5 resize-y py-2.5', FIELD_CLASS)}
              />

              <label htmlFor={`suggest-source-${rawId}`} className={cn('mt-4 block', LABEL_CLASS)}>
                {t.suggestSourceHint}
              </label>
              <input
                id={`suggest-source-${rawId}`}
                type="text"
                value={sourceHint}
                onChange={(event) => {
                  setSourceHint(event.target.value)
                  setError(null)
                }}
                placeholder={t.suggestSourcePlaceholder}
                className={cn('mt-1.5', FIELD_CLASS)}
              />

              <label htmlFor={`suggest-date-${rawId}`} className={cn('mt-4 block', LABEL_CLASS)}>
                {t.suggestResolveDate}
              </label>
              <input
                id={`suggest-date-${rawId}`}
                type="date"
                value={resolveDate}
                onChange={(event) => {
                  setResolveDate(event.target.value)
                  setError(null)
                }}
                className={cn('mt-1.5', FIELD_CLASS)}
              />

              {error && (
                <p
                  role="alert"
                  className="mt-3 break-words rounded-control border border-error bg-error-soft px-3 py-2 text-[12px] font-semibold text-ink"
                >
                  {error}
                </p>
              )}

              <button
                type="submit"
                disabled={submitting}
                className="mt-4 flex min-h-11 w-full items-center justify-center gap-2 rounded-control bg-gold px-4 font-display text-[14px] font-bold text-on-gold shadow-glow-gold transition duration-150 active:bg-gold-press disabled:cursor-not-allowed disabled:bg-inset disabled:text-ink-3 disabled:shadow-none"
              >
                {submitting ? t.suggestSubmitting : t.suggestSubmit}
              </button>
            </form>
          )}
        </div>
      </div>
    </div>
  )
}
