/**
 * Subtitle cues from the script dialogue — the editor's "From Script" action.
 *
 * The same rule the server seed uses (`calliope.timeline.seed`): a clip
 * performs the scene dialogue lines listed in `dialog_lines_covered` (1-based,
 * a JSON array string from SQLite), shown without the `SPEAKER:` prefix and
 * spread evenly across the clip. Cue ids match the seed's, so re-importing
 * merges cleanly.
 */
import type { Scene } from '$lib/api';
import { roundSec } from './timelineUtils';
import type { EditorSubtitleItem } from './types';

const SPEAKER_PREFIX = /^\s*\**[A-Z][A-Z0-9 _.'-]{0,40}(?:\s*\([^)\n]{0,60}\))?\**\s*:\s*/;
const CUE_GAP_SEC = 0.05;
const MIN_CUE_SEC = 0.3;

export function clipDialogLines(scene: Scene, clipIndex: number): string[] {
	const clip = scene.clips?.[clipIndex];
	const covered = clip?.dialog_lines_covered;
	if (!covered || covered.length === 0) return [];
	const lines = (scene.dialog ?? '').split('\n').filter((ln) => ln.trim());
	const out: string[] = [];
	for (const index of covered) {
		if (!Number.isInteger(index) || index < 1 || index > lines.length) continue;
		const raw = lines[index - 1].trim();
		const text = raw.replace(SPEAKER_PREFIX, '').trim() || raw;
		if (text && !out.includes(text)) out.push(text);
	}
	return out;
}

/**
 * `durationFor` supplies each clip's real length (the timeline knows it once
 * probed); planned `clips.duration_sec` is the fallback.
 */
export function scriptCuesFromScenes(
	scenes: Scene[],
	durationFor: (clipId: number) => number | undefined,
): EditorSubtitleItem[] {
	const cues: EditorSubtitleItem[] = [];
	for (const scene of scenes) {
		let startSec = 0;
		scene.clips?.forEach((clip, index) => {
			const duration = Math.max(0.2, durationFor(clip.id) ?? clip.duration_sec ?? 5);
			const lines = clipDialogLines(scene, index);
			if (lines.length > 0) {
				const slot = duration / lines.length;
				lines.forEach((text, i) => {
					const start = startSec + i * slot;
					cues.push({
						id: `sub-clip${clip.id}-${i + 1}`,
						startSec: roundSec(start),
						endSec: roundSec(Math.max(start + MIN_CUE_SEC, start + slot - CUE_GAP_SEC)),
						text,
					});
				});
			}
			startSec = roundSec(startSec + duration);
		});
	}
	return cues;
}
