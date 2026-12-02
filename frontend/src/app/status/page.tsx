'use client';

// Verdict + per-site status from /health/data; per-site bars from /health/history.

import { Alert, Box, Chip, Container, LinearProgress, Paper, Stack, Tooltip, Typography } from '@mui/material';
import Banner from '@/components/Banner';
import { useDataHealth, useDataHistory } from '@/hooks/useShipnoiseApi';
import { SITE_LABELS, type HealthStatus, type SiteHealth } from '@/lib/api';

const COLOR: Record<HealthStatus, string> = { ok: '#1D9E75', warn: '#EF9F27', fail: '#E24B4A' };
const CHECK_TEXT: Record<string, string> = {
  collection: 'collection stalled',
  volume: 'message volume low',
  processing: 'no passages for expected day',
};

function verdict(sites: Record<string, SiteHealth>): { status: HealthStatus; text: string } {
  const bad = Object.entries(sites).filter(([, s]) => s.status !== 'ok');
  if (!bad.length) return { status: 'ok', text: 'All sites collecting and processing normally' };
  const worst: HealthStatus = bad.some(([, s]) => s.status === 'fail') ? 'fail' : 'warn';
  const text = bad
    .map(([site, s]) => {
      const issues = Object.entries(s.checks)
        .filter(([, c]) => c.status !== 'ok')
        .map(([n]) => CHECK_TEXT[n] ?? n);
      return `${SITE_LABELS[site] ?? site}: ${issues.join(', ')}`;
    })
    .join(' · ');
  return { status: worst, text };
}

function Bars({ values, labels, max, color, partialLast, height = 36 }: {
  values: (number | null)[]; labels: string[]; max: number; color: string; partialLast?: boolean; height?: number;
}) {
  return (
    <Box sx={{ display: 'flex', alignItems: 'flex-end', gap: '2px', height }}>
      {values.map((v, i) => {
        if (v === null)
          return <Tooltip key={i} title={`${labels[i]}: not collecting`}><Box sx={{ flex: 1, height: '100%', bgcolor: 'action.hover', borderRadius: '2px' }} /></Tooltip>;
        if (v === 0)
          return <Tooltip key={i} title={`${labels[i]}: 0`}><Box sx={{ flex: 1, height: '100%', border: '1px dashed #E24B4A', borderRadius: '2px' }} /></Tooltip>;
        const partial = partialLast && i === values.length - 1;
        return (
          <Tooltip key={i} title={`${labels[i]}: ${v}${partial ? ' (hour in progress)' : ''}`}>
            <Box sx={{ flex: 1, height: `${Math.max(8, (v / max) * 100)}%`, bgcolor: partial ? 'grey.400' : color, borderRadius: '2px' }} />
          </Tooltip>
        );
      })}
    </Box>
  );
}

const GRID = { display: 'grid', gridTemplateColumns: { xs: '1fr', md: '160px minmax(0,2fr) minmax(0,1fr)' }, gap: 2, alignItems: 'center' };

export default function StatusPage() {
  const { data, error, isLoading, dataUpdatedAt } = useDataHealth();
  const history = useDataHistory();
  const v = data ? verdict(data.sites) : null;

  return (
    <Box sx={{ minHeight: '100vh' }}>
      <Banner />
      <Container maxWidth={false} sx={{ maxWidth: '72rem', px: { xs: 2, sm: 3 }, py: 3 }}>
        <Typography variant="h5" sx={{ fontWeight: 600, mb: 2 }}>Pipeline Status</Typography>
        {error && <Alert severity="error" sx={{ mb: 2 }}>Could not reach the Shipnoise API: {(error as Error).message}</Alert>}
        {isLoading && <LinearProgress sx={{ mb: 2 }} />}

        {v && (
          <Paper variant="outlined" sx={{ p: 2, mb: 2, borderRadius: 2, borderLeft: `6px solid ${COLOR[v.status]}` }}>
            <Typography variant="h6" sx={{ fontWeight: 600 }}>{v.text}</Typography>
            <Typography variant="body2" sx={{ color: 'text.secondary' }}>
              Checked {new Date(dataUpdatedAt).toLocaleTimeString()} · refreshes every minute
            </Typography>
          </Paper>
        )}

        {data && (
          <Paper variant="outlined" sx={{ p: 2, borderRadius: 2 }}>
            {history.error && <Alert severity="warning" sx={{ mb: 2 }}>History unavailable: {(history.error as Error).message}</Alert>}
            <Box sx={{ ...GRID, mb: 1, color: 'text.secondary', fontSize: 12, display: { xs: 'none', md: 'grid' } }}>
              <span />
              <span>AIS messages per hour · last 48 h</span>
              <span>Ship passages recorded per day · last 7 days</span>
            </Box>
            {Object.entries(data.sites).map(([site, health]) => {
              const h = history.data?.sites[site];
              const hourly = h?.hourly_messages ?? [];
              const daily = h?.daily_passages ?? [];
              const hourMax = Math.max(1, ...hourly.filter((x) => !x.partial).map((x) => x.messages ?? 0));
              const dayMax = Math.max(1, ...daily.map((x) => x.passages));
              const hourLabel = (iso: string) =>
                new Date(iso).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
              const dayLabel = (d: string) => `${d.slice(4, 6)}/${d.slice(6)}`;
              return (
                <Box key={site} sx={{ ...GRID, py: 1.5, borderTop: '1px solid', borderColor: 'divider' }}>
                  <Stack spacing={0.5}>
                    <Typography sx={{ fontWeight: 600 }}>{SITE_LABELS[site] ?? site}</Typography>
                    <Chip size="small" label={health.status.toUpperCase()}
                      sx={{ alignSelf: 'flex-start', bgcolor: COLOR[health.status], color: '#fff', fontWeight: 600 }} />
                  </Stack>
                  <Box>
                    <Bars values={hourly.map((x) => x.messages)} labels={hourly.map((x) => hourLabel(x.hour_utc))}
                      max={hourMax} color="#1D9E75" partialLast />
                    {hourly.length > 0 && (
                      <Stack direction="row" justifyContent="space-between" sx={{ fontSize: 11, color: 'text.secondary' }}>
                        <span>{hourLabel(hourly[0].hour_utc)}</span><span>now</span>
                      </Stack>
                    )}
                  </Box>
                  <Box>
                    <Bars values={daily.map((x) => x.passages)} labels={daily.map((x) => dayLabel(x.date))}
                      max={dayMax} color="#534AB7" />
                    {daily.length > 0 && (
                      <Stack direction="row" justifyContent="space-between" sx={{ fontSize: 11, color: 'text.secondary' }}>
                        <span>{dayLabel(daily[0].date)}</span>
                        <span>{dayLabel(daily[daily.length - 1].date)}: {daily[daily.length - 1].passages}</span>
                      </Stack>
                    )}
                  </Box>
                </Box>
              );
            })}
            <Stack direction="row" spacing={2} sx={{ mt: 2, fontSize: 12, color: 'text.secondary' }}>
              <span>▭ gray = not collecting</span><span>light bar = hour in progress</span><span style={{ color: '#E24B4A' }}>dashed red = zero passages</span>
            </Stack>
          </Paper>
        )}
      </Container>
    </Box>
  );
}
