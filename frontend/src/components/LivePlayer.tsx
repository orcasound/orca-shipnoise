'use client';

import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Box, IconButton, Paper, Typography } from '@mui/material';
import { X } from 'lucide-react';
import VideoJS from '@/components/VideoJS';
import { resolveLiveStream, type LiveStream } from '@/lib/liveStream';

interface LivePlayerProps {
  slug: string;
  name: string;
  onClose: () => void;
}

/**
 * Docked audio player for one hydrophone's live stream. Changing `slug`
 * switches the stream in place, so listeners can hop from node to node.
 */
export default function LivePlayer({ slug, name, onClose }: LivePlayerProps) {
  const { data: stream = null, error } = useQuery<LiveStream>({
    queryKey: ['liveStream', slug],
    queryFn: ({ signal }) => resolveLiveStream(slug, signal),
    // Re-check on every switch: nodes go offline and start new streams daily.
    staleTime: 0,
    gcTime: 0,
    retry: false,
  });
  // Playback errors belong to one stream, so a new URL starts clean.
  const [playbackError, setPlaybackError] = useState<{ url: string; message: string } | null>(null);

  const liveUrl = stream?.status === 'live' ? stream.url : null;

  // Stable options object — only recreated when the stream URL changes
  const videoJsOptions = useMemo(
    () => ({
      autoplay: true,
      controls: true,
      audioOnlyMode: true,
      liveui: true,
      preload: 'auto',
      sources: liveUrl ? [{ src: liveUrl, type: 'application/x-mpegURL' }] : undefined,
    }),
    [liveUrl],
  );

  const playbackMessage = playbackError?.url === liveUrl ? playbackError.message : null;

  let statusText: string;
  if (error) statusText = `Couldn’t reach the stream (${error.message})`;
  else if (stream === null) statusText = 'Connecting…';
  else if (stream.status === 'offline') statusText = stream.reason;
  else statusText = playbackMessage ?? 'Live';

  return (
    <Paper
      elevation={6}
      sx={{
        position: 'fixed',
        left: 0,
        right: 0,
        bottom: 0,
        zIndex: 1200,
        borderRadius: 0,
        px: { xs: 2, sm: 3 },
        py: 1.5,
      }}
    >
      <Box
        sx={{
          maxWidth: '90rem',
          mx: 'auto',
          display: 'flex',
          alignItems: 'center',
          gap: 2,
          flexWrap: { xs: 'wrap', sm: 'nowrap' },
        }}
      >
        <Box sx={{ minWidth: 0, flexShrink: 0 }}>
          <Typography variant="subtitle1" sx={{ fontWeight: 600 }} noWrap>
            {name}
          </Typography>
          <Typography
            variant="body2"
            sx={{ color: stream?.status === 'live' && !playbackMessage ? 'success.main' : 'text.secondary' }}
          >
            {statusText}
          </Typography>
        </Box>
        <Box sx={{ flex: 1, minWidth: 0 }}>
          {liveUrl && (
            // Keyed by URL so each stream gets a fresh player; switching to an
            // offline node unmounts it and stops the previous node's audio.
            <VideoJS
              key={liveUrl}
              options={videoJsOptions}
              onReady={(player) => {
                player.on('error', () =>
                  setPlaybackError({ url: liveUrl, message: 'Playback error — try again' }),
                );
                player.on('playing', () => setPlaybackError(null));
              }}
            />
          )}
        </Box>
        <IconButton aria-label="Stop listening" onClick={onClose}>
          <X size={20} />
        </IconButton>
      </Box>
    </Paper>
  );
}
