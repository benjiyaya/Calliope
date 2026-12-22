/**
 * Video editor document types — opentv's `EditorTimelineState`, ported verbatim.
 * The camelCase keys ARE the server's wire format (`calliope.timeline.models`),
 * so this document round-trips without translation.
 *
 * Ported from nexu-io/opentv `shared/types.ts` (Apache-2.0).
 */

export type EditorTransitionType =
	'none' | 'fade' | 'dissolve' | 'wipeleft' | 'wiperight' | 'slideleft';

export type EditorFilterPreset = 'none' | 'cinema' | 'noir' | 'warm' | 'cool' | 'vivid';

export type EditorTrackKind = 'video' | 'audio-vo' | 'audio-bgm' | 'audio-sfx';

export type EditorClipKind = 'video' | 'image' | 'audio';

export type EditorAspectRatio = '16:9' | '9:16' | '1:1' | '4:3';

export type EditorResolution = '720p' | '1080p';

export type SubtitleStyleKind = 'classic' | 'cinema' | 'vivid';

export interface EditorTimelineClip {
	id: string;
	label: string;
	track: EditorTrackKind;
	/** Absolute path under the assets dir, served by `/api/file`. */
	assetPath: string;
	kind: EditorClipKind;
	startSec: number;
	durationSec: number;
	sourceDurationSec?: number;
	trimStartSec?: number;
	trimEndSec?: number;
	speed?: number;
	volume?: number;
	muted?: boolean;
	brightness?: number;
	contrast?: number;
	saturation?: number;
	filterPreset?: EditorFilterPreset;
	/** How this clip enters from the previous video-track clip. */
	transitionIn?: EditorTransitionType;
	transitionDurationSec?: number;
	/** Calliope: the project clip / render job this came from (media bin badge). */
	clipId?: number;
	jobId?: number;
	thumbnailUrl?: string;
}

export interface EditorSubtitleItem {
	style?: SubtitleStyleKind;
	id: string;
	startSec: number;
	endSec: number;
	text: string;
}

export interface EditorTimelineState {
	aspectRatio: EditorAspectRatio;
	fps: number;
	resolution: EditorResolution;
	clips: EditorTimelineClip[];
	subtitles: EditorSubtitleItem[];
	defaultSubtitleStyle?: SubtitleStyleKind;
	/** Burn captions into the picture. Unset = burn when cues exist (opentv default). */
	burnSubtitles?: boolean;
	/**
	 * Calliope: with `burnSubtitles: false`, ship the cues as a selectable soft
	 * track + .srt sidecar instead of dropping them. Burn wins when both are set.
	 */
	softSubtitles?: boolean;
	keepClipAudio?: boolean;
	lastRenderedAssetPath?: string;
}

/** How cues reach the export (see `subtitleMode`). */
export type SubtitleMode = 'off' | 'soft' | 'burn';
