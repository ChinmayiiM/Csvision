import {
  ArcElement,
  BarElement,
  CategoryScale,
  Chart as ChartJS,
  Filler,
  Legend,
  LinearScale,
  LineElement,
  PointElement,
  Title,
  Tooltip,
} from 'chart.js';

let registered = false;

export function ensureChartsRegistered() {
  if (registered) {
    return;
  }
  ChartJS.register(
    CategoryScale,
    LinearScale,
    BarElement,
    PointElement,
    LineElement,
    ArcElement,
    Title,
    Tooltip,
    Legend,
    Filler,
  );
  registered = true;
}

export const DEFAULT_SERIES_PALETTE = [
  '#0f766e',
  '#1d4ed8',
  '#d97706',
  '#7c3aed',
  '#dc2626',
  '#0891b2',
  '#059669',
  '#4f46e5',
  '#be123c',
  '#65a30d',
];

export function formatDisplayValue(rawValue, { numberFormat = null, nullDisplay = 'dash', nullLabel = null } = {}) {
  if (rawValue === null || rawValue === undefined || rawValue === '') {
    if (nullDisplay === 'empty') {
      return '';
    }
    if (nullDisplay === 'zero') {
      return '0';
    }
    if (nullDisplay === 'custom_label' && nullLabel) {
      return nullLabel;
    }
    if (nullDisplay === 'na') {
      return 'N/A';
    }
    return '—';
  }

  if (typeof rawValue === 'boolean') {
    return rawValue ? 'true' : 'false';
  }

  if (typeof rawValue === 'number' && Number.isFinite(rawValue)) {
    const mode = numberFormat?.mode || 'default';
    const decimals = typeof numberFormat?.decimals === 'number' ? numberFormat.decimals : undefined;
    const useGrouping = numberFormat?.thousands_separator !== false;
    const prefix = numberFormat?.prefix || '';
    const suffix = numberFormat?.suffix || '';

    let formatted;
    if (mode === 'percent') {
      const pctVal = Math.abs(rawValue) <= 1 ? rawValue * 100 : rawValue;
      formatted = `${pctVal.toLocaleString(undefined, {
        useGrouping,
        minimumFractionDigits: decimals ?? 1,
        maximumFractionDigits: decimals ?? 2,
      })}%`;
    } else if (mode === 'compact') {
      formatted = new Intl.NumberFormat(undefined, {
        notation: 'compact',
        maximumFractionDigits: decimals ?? 2,
      }).format(rawValue);
    } else if (mode === 'currency' || mode === 'currency_symbol') {
      formatted = rawValue.toLocaleString(undefined, {
        useGrouping,
        minimumFractionDigits: decimals ?? 2,
        maximumFractionDigits: decimals ?? 2,
      });
      return `${prefix || '$'}${formatted}${suffix}`;
    } else {
      formatted = rawValue.toLocaleString(undefined, {
        useGrouping,
        ...(decimals !== undefined
          ? { minimumFractionDigits: decimals, maximumFractionDigits: decimals }
          : { maximumFractionDigits: 4 }),
      });
    }
    return `${prefix}${formatted}${suffix}`;
  }

  return String(rawValue);
}

export function hexWithAlpha(hex, alpha = 0.2) {
  if (typeof hex !== 'string' || !/^#[0-9a-fA-F]{6}$/.test(hex)) {
    return `rgba(15, 118, 110, ${alpha})`;
  }
  const r = Number.parseInt(hex.slice(1, 3), 16);
  const g = Number.parseInt(hex.slice(3, 5), 16);
  const b = Number.parseInt(hex.slice(5, 7), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}
