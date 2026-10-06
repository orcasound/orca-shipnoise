'use client';

import { useState } from 'react';
import dynamic from 'next/dynamic';
import { Box, Button, Container, Grid, Paper, Typography } from '@mui/material';
import { Headphones, Volume2 } from 'lucide-react';
import Banner from '@/components/Banner';
import LiveClock from '@/components/LiveClock';
import LivePlayer from '@/components/LivePlayer';
import { useAisSite, useAisSites } from '@/hooks/useShipnoiseApi';
import type { SiteMapSite } from '@/components/SiteMap';

const SiteMap = dynamic(() => import('@/components/SiteMap'), {
  ssr: false,
});

function formatUpdatedLabel(updatedAt: string | null): string {
  if (!updatedAt) return 'Waiting for first update…';
  const ageSec = Math.max(0, (Date.now() - new Date(updatedAt).getTime()) / 1000);
  if (ageSec < 60) return 'Updated just now';
  const ageMin = Math.round(ageSec / 60);
  return `Updated ${ageMin} min ago`;
}

interface SiteTileProps {
  site: SiteMapSite;
  isListening: boolean;
  onListen: () => void;
}

function SiteTile({ site, isListening, onListen }: SiteTileProps) {
  const { data, isLoading } = useAisSite(site.slug);
  const vessels = data?.vessels ?? [];

  return (
    <Paper
      variant="outlined"
      sx={{
        overflow: 'hidden',
        borderRadius: 2,
        borderColor: isListening ? 'primary.main' : undefined,
        borderWidth: isListening ? 2 : 1,
      }}
    >
      <Box sx={{ aspectRatio: '4 / 3', bgcolor: '#e8edf1' }}>
        {isLoading ? (
          <Box
            sx={{
              height: '100%',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
            }}
          >
            <Typography variant="body2" sx={{ color: '#6b7c85' }}>
              Loading map…
            </Typography>
          </Box>
        ) : (
          <SiteMap site={site} vessels={vessels} />
        )}
      </Box>
      <Box sx={{ p: 1.5 }}>
        <Box sx={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: 1 }}>
          <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
            {site.name}
          </Typography>
          <Button
            size="small"
            variant={isListening ? 'contained' : 'outlined'}
            startIcon={isListening ? <Volume2 size={16} /> : <Headphones size={16} />}
            onClick={onListen}
            sx={{ flexShrink: 0 }}
          >
            {isListening ? 'Listening' : 'Listen'}
          </Button>
        </Box>
        <Typography variant="body2" sx={{ color: 'text.secondary' }}>
          {vessels.length} vessel{vessels.length === 1 ? '' : 's'} nearby &middot;{' '}
          {formatUpdatedLabel(data?.updated_at ?? null)}
        </Typography>
      </Box>
    </Paper>
  );
}

export default function AisMapsPage() {
  const { data: sites, isLoading, isError } = useAisSites();
  const [listeningSite, setListeningSite] = useState<SiteMapSite | null>(null);

  // The node list comes from the backend (ais_service.SITES) via GET /ais/sites.
  // Sort north -> south so the grid still reads geographically, top to bottom.
  const orderedSites: SiteMapSite[] = (sites ?? [])
    .map((s) => ({
      slug: s.slug,
      name: s.name,
      lat: s.lat,
      lon: s.lon,
      radiusNm: s.radius_nm,
    }))
    .sort((a, b) => b.lat - a.lat);

  return (
    <Box sx={{ minHeight: '100vh', pb: listeningSite ? 12 : 0 }}>
      <Banner />
      <Container
        maxWidth={false}
        sx={{
          maxWidth: '90rem',
          px: { xs: 2, sm: 3 },
          py: { xs: 2, lg: 3 },
        }}
      >
        <Box sx={{ mb: 2 }}>
          <Typography variant="h5" sx={{ fontWeight: 600 }}>
            Nearby Ship Traffic
          </Typography>
          <LiveClock sx={{ color: 'text.secondary', mt: 0.5 }} />
        </Box>
        {isLoading ? (
          <Typography variant="body2" sx={{ color: 'text.secondary' }}>
            Loading hydrophone sites…
          </Typography>
        ) : isError ? (
          <Typography variant="body2" color="error">
            Couldn’t load hydrophone sites from the backend.
          </Typography>
        ) : (
          <Grid container spacing={2}>
            {orderedSites.map((site) => (
              <Grid key={site.slug} size={{ xs: 12, sm: 6, md: 4 }}>
                <SiteTile
                  site={site}
                  isListening={listeningSite?.slug === site.slug}
                  onListen={() => setListeningSite(site)}
                />
              </Grid>
            ))}
          </Grid>
        )}
      </Container>
      {listeningSite && (
        <LivePlayer
          slug={listeningSite.slug}
          name={listeningSite.name}
          onClose={() => setListeningSite(null)}
        />
      )}
    </Box>
  );
}
