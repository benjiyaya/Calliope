/**
 * Editor subtitle styles and their media colors.
 *
 * Ported from nexu-io/opentv `shared/editor-subtitle.ts` (Apache-2.0). The
 * colors are independent of the application's light or dark theme — they are
 * burned into the picture, so the server (`calliope.timeline.srt`) uses the
 * same values.
 */

export type SubtitleStyleKind = 'classic' | 'cinema' | 'vivid';

export const subtitleInk = {
	white: '#ffffff',
	black: '#000000',
	yellow: '#ffdc32',
	classicBar: '#000000d6',
	vividBar: '#000000a3',
} as const;
