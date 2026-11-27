/**
 * Bonsai — chip w pasku stanu i okno lokalnego llama-servera (bonsai.service).
 *
 * Jeden plik ESM: tylko `@hermes/plugin-sdk` + `react*` (loader odrzuca inne
 * specyfikatory). Czyste funkcje mapowania payloadu na widok są eksportowane —
 * `node --test` importuje ten plik z podstawionym SDK.
 *
 * Backend: `/api/plugins/bonsai/*` (patrz `dashboard/plugin_api.py`).
 */

import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
  ScrollArea,
  Separator,
  Skeleton,
  StatusDot
} from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'
import { useCallback, useEffect, useState } from 'react'

const ID = 'bonsai'
const NAME = 'Bonsai'
const POLL_MS = 10_000

export const STATE_LABELS = {
  running: 'działa',
  stopped: 'zatrzymane',
  starting: 'uruchamiam…',
  stopping: 'zatrzymuję…',
  error: 'błąd',
  unavailable: 'niedostępne',
  unknown: '?'
}

const STATE_TONES = {
  running: 'good',
  stopped: 'muted',
  starting: 'warn',
  stopping: 'warn',
  error: 'bad',
  unavailable: 'bad',
  unknown: 'muted'
}

const STATE_ACTIONS = {
  running: ['stop', 'restart'],
  stopped: ['start'],
  error: ['start', 'restart'],
  starting: [],
  stopping: [],
  unavailable: [],
  unknown: []
}

export const ACTION_LABELS = { start: 'Uruchom', stop: 'Zatrzymaj', restart: 'Restart' }

export const ACTION_PATHS = { start: '/start', stop: '/stop', restart: '/restart' }

/** Model 27B ładuje się ~40–60 s; start czeka w backendzie do 120 s. */
export const ACTION_TIMEOUTS = { start: 135000, stop: 30000, restart: 150000 }

const EMPTY = { state: 'unknown', label: STATE_LABELS.unknown, tone: 'muted', actions: [], chip: `${NAME} · ?` }

export async function callAction(ctx, action) {
  const path = ACTION_PATHS[action]
  if (!path) throw new Error(`nieznana akcja: ${action}`)
  return ctx.rest(path, { method: 'POST', timeoutMs: ACTION_TIMEOUTS[action] })
}

export const ACTION_CALLS = {
  start: ctx => callAction(ctx, 'start'),
  stop: ctx => callAction(ctx, 'stop'),
  restart: ctx => callAction(ctx, 'restart')
}

/** Drugi klik w trakcie przejścia wraca jako 409; most IPC gubi własności błędu. */
export function isBusyError(error) {
  if (!error || typeof error !== 'object') return false
  if (error.statusCode === 409) return true
  return /\b409\b/.test(typeof error.message === 'string' ? error.message : '')
}

export function formatUptime(seconds) {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds < 0) return null
  const total = Math.floor(seconds)
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  if (hours > 0) return `${hours} h ${String(minutes).padStart(2, '0')} min`
  if (minutes > 0) return `${minutes} min ${total % 60} s`
  return `${total} s`
}

/** Payload `/status` (albo błąd transportu) → to, co rysuje chip i okno. */
export function statusView(payload, transportError) {
  if (transportError || !payload || typeof payload !== 'object') return { ...EMPTY }

  const state = STATE_LABELS[payload.state] ? payload.state : 'unknown'
  const label = state === 'running' && payload.unit_state && payload.unit_state !== 'active'
    ? 'działa (poza usługą)'
    : STATE_LABELS[state]
  const model = payload.model && typeof payload.model === 'object' ? payload.model : null
  return {
    state,
    label,
    tone: STATE_TONES[state] || STATE_TONES.unknown,
    actions: state === 'unknown' ? [] : STATE_ACTIONS[state] || [],
    chip: state === 'running' ? NAME : `${NAME} · ${state === 'error' ? 'błąd' : state === 'unavailable' ? 'brak' : '?'}`,
    unit: payload.unit || 'bonsai.service',
    port: typeof payload.port === 'number' ? payload.port : null,
    baseUrl: payload.base_url || null,
    pid: typeof payload.pid === 'number' ? payload.pid : null,
    uptime: formatUptime(payload.uptime_seconds),
    modelId: model ? model.id || null : null,
    lastError: payload.last_error || null,
    restarts: typeof payload.restarts === 'number' ? payload.restarts : 0,
    checkedAt: payload.checked_at || null
  }
}

const CHIP_STYLE = {
  display: 'inline-flex',
  alignItems: 'center',
  gap: '5px',
  padding: '2px 8px',
  borderRadius: '6px',
  border: '1px solid var(--ui-border)',
  background: 'transparent',
  color: 'inherit',
  font: 'inherit',
  fontSize: '0.75rem',
  cursor: 'pointer'
}
const ROW_STYLE = { display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '10px', fontSize: '0.8125rem' }
const HINT_STYLE = { color: 'var(--ui-text-tertiary)', fontSize: '0.6875rem', margin: 0 }

function Row({ label, value }) {
  if (!value) return null
  return jsxs('div', {
    style: ROW_STYLE,
    children: [
      jsx('span', { style: HINT_STYLE, children: label }),
      jsx('span', { style: { fontVariantNumeric: 'tabular-nums' }, children: value })
    ]
  })
}

function Chip({ ctx, embedded = false }) {
  const [view, setView] = useState(EMPTY)
  const [open, setOpen] = useState(false)
  const [loading, setLoading] = useState(true)
  const [pending, setPending] = useState(null)
  const [note, setNote] = useState(null)
  const [offline, setOffline] = useState(false)

  const load = useCallback(async () => {
    try {
      const payload = await ctx.rest('/status', { timeoutMs: 15000 })
      setView(statusView(payload, false))
      setOffline(false)
    } catch (error) {
      // Znany stan zostaje na ekranie jako nieaktualny — wyczyszczenie ukryłoby
      // ostatni znany obraz przed użytkownikiem.
      setView(previous => ({ ...previous, stale: true }))
      setOffline(true)
    } finally {
      setLoading(false)
    }
  }, [ctx])

  useEffect(() => {
    load()
    return ctx.setInterval(() => {
      if (typeof document !== 'undefined' && document.visibilityState === 'visible') load()
    }, POLL_MS)
  }, [load, ctx])

  useEffect(() => {
    if (embedded) load()
  }, [embedded, load])

  const run = useCallback(
    async action => {
      setPending(action)
      setNote(null)
      try {
        const result = await ACTION_CALLS[action](ctx)
        if (result && result.status) setView(statusView(result.status, false))
        if (result && result.ok === false) setNote((result.status && result.status.last_error) || 'akcja nie powiodła się')
      } catch (error) {
        if (isBusyError(error)) setNote('inna akcja w toku — czekam na stan')
        else {
          setNote(error && error.message ? error.message : String(error))
          setView(statusView(null, true))
        }
      } finally {
        setPending(null)
        load()
      }
    },
    [ctx, load]
  )

  const busy = pending !== null
  const chipTone = offline ? 'muted' : view.tone
  const chipText = offline ? `${NAME} · ?` : view.chip

  const body = loading
    ? jsx(Skeleton, { style: { height: '3rem' } })
    : jsxs('div', {
        style: { display: 'flex', flexDirection: 'column', gap: '6px' },
        children: [
          jsx(Row, { label: 'usługa', value: view.unit }),
          jsx(Row, { label: 'PID', value: view.pid ? String(view.pid) : null }),
          jsx(Row, { label: 'port', value: view.port ? String(view.port) : null }),
          jsx(Row, { label: 'model', value: view.modelId }),
          jsx(Row, { label: 'czas działania', value: view.uptime }),
          jsx(Row, { label: 'restarty', value: view.restarts ? String(view.restarts) : null }),
          view.lastError ? jsx('p', { style: { ...HINT_STYLE, color: 'var(--ui-danger, #d64545)' }, children: view.lastError }) : null,
          note ? jsx('p', { style: HINT_STYLE, children: note }) : null,
          offline ? jsx('p', { style: HINT_STYLE, children: 'brak połączenia z backendem — stan nieaktualny' }) : null
        ]
      })

  const controls = jsxs('div', {
    style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '10px' },
    children: [
      ...(view.actions || []).map(action =>
        jsx(
          Button,
          {
            size: 'sm',
            variant: action === 'restart' ? 'secondary' : 'outline',
            disabled: busy,
            onClick: () => run(action),
            children: pending === action ? `${ACTION_LABELS[action]}…` : ACTION_LABELS[action]
          },
          action
        )
      ),
      jsx(Button, { size: 'sm', variant: 'ghost', disabled: busy, onClick: load, children: 'Odśwież' })
    ]
  })

  if (embedded) {
    return jsx(ScrollArea, {
      style: { height: '100%', padding: '10px 12px' },
      children: jsxs('div', {
        children: [
          jsxs('div', {
            style: { ...ROW_STYLE, marginBottom: '8px' },
            children: [
              jsxs('div', {
                style: { display: 'flex', alignItems: 'center', gap: '6px' },
                children: [jsx(StatusDot, { tone: view.tone }), jsx('strong', { children: NAME }), jsx(Badge, { children: view.label })]
              }),
              view.baseUrl ? jsx('span', { style: HINT_STYLE, children: view.baseUrl }) : null
            ]
          }),
          body,
          jsx(Separator, { style: { margin: '10px 0' } }),
          controls,
          jsx('p', { style: { ...HINT_STYLE, marginTop: '10px' }, children: 'Hermes używa tego serwera przez alias modelu `bonsai` (providers.bonsai w config.yaml).' })
        ]
      })
    })
  }

  return jsx(Dialog, {
    open,
    onOpenChange: next => {
      setOpen(next)
      if (next) load()
    },
    children: [
      jsx(DialogTrigger, {
        asChild: true,
        children: jsx('button', {
          type: 'button',
          title: `${NAME} — ${view.label}`,
          'aria-label': `${NAME} — ${view.label}`,
          style: CHIP_STYLE,
          children: jsxs('span', {
            style: { display: 'inline-flex', alignItems: 'center', gap: '5px' },
            children: [jsx(StatusDot, { tone: chipTone }), jsx('span', { children: chipText })]
          })
        })
      }),
      jsx(DialogContent, {
        style: { maxWidth: '420px' },
        children: [
          jsxs(DialogHeader, {
            children: [
              jsxs('div', {
                style: { display: 'flex', alignItems: 'center', gap: '8px' },
                children: [jsx(StatusDot, { tone: view.tone }), jsx(DialogTitle, { children: NAME }), jsx(Badge, { children: view.label })]
              }),
              jsx(DialogDescription, {
                children: 'Lokalny llama-server z modelem Ternary Bonsai 2 27B (GPU). Start i stop sterują usługą bonsai.service.'
              })
            ]
          }),
          jsx(ScrollArea, { style: { maxHeight: '50vh' }, children: body }),
          jsx(Separator, {}),
          controls
        ]
      })
    ]
  })
}

export function BonsaiPanel({ ctx }) {
  return jsx(Chip, { ctx, embedded: true })
}

export default {
  id: ID,
  name: NAME,
  register(ctx) {
    ctx.register({ id: 'chip', area: 'statusBar.right', order: 91, render: () => jsx(Chip, { ctx }) })
    ctx.register({
      id: 'bonsai-pane',
      area: 'panes',
      title: NAME,
      data: { placement: 'right', width: '420px' },
      render: () => jsx(BonsaiPanel, { ctx })
    })
  }
}
