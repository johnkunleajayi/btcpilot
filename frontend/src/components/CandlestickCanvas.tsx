import { useEffect, useRef, useState } from 'react'
import { CandlestickSeries, ColorType, createChart, CrosshairMode, type IChartApi,
  type ISeriesApi, type MouseEventParams, type Time, type UTCTimestamp } from 'lightweight-charts'
import { format } from '../format'
import type { ChartCandle } from './BitcoinChart'

const axisPrice = new Intl.NumberFormat('en-NG', { maximumFractionDigits: 0 })
const metrics = [['Open', 'open'], ['High', 'high'], ['Low', 'low'], ['Close', 'close']] as const

export default function CandlestickCanvas({ candles }: { candles: ChartCandle[] }) {
  const container = useRef<HTMLDivElement>(null)
  const chartRef = useRef<IChartApi | null>(null)
  const seriesRef = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const initialized = useRef(false)
  const [hoveredTime, setHoveredTime] = useState<number>()

  useEffect(() => {
    if (!container.current) return
    const chart = createChart(container.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: '#101b21' }, textColor: '#afbfca',
        fontFamily: 'system-ui, sans-serif', attributionLogo: false },
      grid: { vertLines: { color: '#22343e' }, horzLines: { color: '#22343e' } },
      crosshair: { mode: CrosshairMode.Magnet,
        vertLine: { color: '#9cb0c396', labelBackgroundColor: '#385059' },
        horzLine: { color: '#9cb0c396', labelBackgroundColor: '#385059' } },
      rightPriceScale: { borderColor: '#385059', scaleMargins: { top: 0.12, bottom: 0.12 } },
      timeScale: { borderColor: '#385059', timeVisible: true, secondsVisible: false, rightOffset: 4 },
      localization: { locale: 'en-NG', priceFormatter: (value: number) => axisPrice.format(value) },
      handleScroll: { vertTouchDrag: false },
    })
    const series = chart.addSeries(CandlestickSeries, {
      upColor: '#41c9a1', wickUpColor: '#41c9a1', borderUpColor: '#41c9a1',
      downColor: '#f07987', wickDownColor: '#f07987', borderDownColor: '#f07987',
      priceFormat: { type: 'price', minMove: 1, precision: 0 },
    })
    chartRef.current = chart
    seriesRef.current = series

    const crosshair = ({ time }: MouseEventParams<Time>) => setHoveredTime(typeof time === 'number' ? time : undefined)
    chart.subscribeCrosshairMove(crosshair)
    return () => {
      chart.unsubscribeCrosshairMove(crosshair)
      chart.remove()
      chartRef.current = null
      seriesRef.current = null
      initialized.current = false
    }
  }, [])

  useEffect(() => {
    seriesRef.current?.setData(candles.map(({ time, open, high, low, close }) => ({
      time: time as UTCTimestamp, open, high, low, close,
    })))
    if (!initialized.current) {
      chartRef.current?.timeScale().fitContent()
      initialized.current = true
    }
  }, [candles])

  const selected = candles.find(candle => candle.time === hoveredTime) ?? candles.at(-1)
  return <>
    <div className="flex flex-wrap items-center justify-between gap-2 px-4 pt-3 sm:px-6">
      <dl className="flex flex-wrap gap-x-3 gap-y-1 text-xs tabular-nums">
        {metrics.map(([label, key]) => <div className="flex gap-1.5" key={key}>
          <dt className="text-text/65">{label}</dt>
          <dd>{format(selected ? String(selected[key]) : null)}</dd>
        </div>)}
      </dl>
      <button type="button" className="bg-transparent px-1 py-0.5 text-xs text-accent hover:underline focus-visible:outline-2 focus-visible:outline-accent"
        onClick={() => chartRef.current?.timeScale().fitContent()}>Reset view</button>
    </div>
    <div ref={container} role="img" aria-label="BTC/NGN price candles with interactive time and price axes"
      className="h-78 w-full min-w-0 overflow-hidden sm:h-96" />
  </>
}

