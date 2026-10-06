// Live hydrophone audio, read straight from Orcasound's public S3 bucket the
// same way live.orcasound.net does: each node writes the start time of its
// current stream to latest.txt, and the HLS playlist lives under that time.
const AUDIO_BUCKET_URL = 'https://audio-orcasound-net.s3.amazonaws.com';

// A live playlist is rewritten every ~10 s; one this old means the node stopped.
const STALE_PLAYLIST_MS = 2 * 60 * 1000;

export type LiveStream =
  | { status: 'live'; url: string }
  | { status: 'offline'; reason: string };

// Site slugs match Orcasound feed slugs (e.g. "north-sjc" -> "rpi_north_sjc").
export function nodeNameForSlug(slug: string): string {
  return `rpi_${slug.replace(/-/g, '_')}`;
}

export async function resolveLiveStream(slug: string, signal?: AbortSignal): Promise<LiveStream> {
  const node = nodeNameForSlug(slug);

  const latestRes = await fetch(`${AUDIO_BUCKET_URL}/${node}/latest.txt`, {
    cache: 'no-store',
    signal,
  });
  if (!latestRes.ok) return { status: 'offline', reason: 'No live stream for this node' };
  const timestamp = (await latestRes.text()).trim();

  const url = `${AUDIO_BUCKET_URL}/${node}/hls/${timestamp}/live.m3u8`;
  const playlistRes = await fetch(url, { method: 'HEAD', cache: 'no-store', signal });
  if (!playlistRes.ok) return { status: 'offline', reason: 'Hydrophone is offline' };

  const lastModified = playlistRes.headers.get('last-modified');
  if (lastModified && Date.now() - new Date(lastModified).getTime() > STALE_PLAYLIST_MS) {
    return { status: 'offline', reason: 'Hydrophone stopped streaming' };
  }

  return { status: 'live', url };
}
