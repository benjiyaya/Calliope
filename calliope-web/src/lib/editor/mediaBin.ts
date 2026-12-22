/**
 * Media bin contents for the video editor.
 *
 * Calliope-specific: opentv's bin lists canvas nodes (every node with output
 * assets); Calliope's media lives in the project's tables, so the two bin tabs
 * are assembled here from what the Video stage already queries.
 */
import { assetUrl, type Character, type Item, type Job, type Location, type Scene } from '$lib/api';
import type { MediaBinItem } from './editorStore.svelte';

const VIDEO_EXT = /\.(mp4|webm|mov)$/i;

/** "#3" for a scene's only clip, "#3.2" for shot 2 of 3+ (queue labels). */
export function clipRef(sceneOrder: number, clipOrder: number, multi: boolean): string {
	return multi ? `#${sceneOrder}.${clipOrder}` : `#${sceneOrder}`;
}

/**
 * Tab "Clips": every rendered project clip in playback order, then the older
 * takes (finished video jobs whose output is no longer the clip's render).
 */
export function clipBinItems(scenes: Scene[], jobs: Job[]): MediaBinItem[] {
	const items: MediaBinItem[] = [];
	const live = new Set<string>();
	for (const scene of scenes) {
		const multi = (scene.clips?.length ?? 0) > 1;
		const heading = (scene.heading ?? '').trim() || `Scene ${scene.order_index}`;
		for (const clip of scene.clips ?? []) {
			if (!clip.clip_path || !VIDEO_EXT.test(clip.clip_path)) continue;
			live.add(clip.clip_path);
			items.push({
				id: `clip-${clip.id}`,
				label: `${clipRef(scene.order_index, clip.order_index, multi)} · ${heading}`,
				kind: 'video',
				path: clip.clip_path,
				durationSec: clip.duration_sec ?? undefined,
				thumbnailUrl: `${assetUrl(clip.clip_path)}#t=0.1`,
				clipId: clip.id,
			});
		}
	}
	for (const job of jobs) {
		if (job.status !== 'done') continue;
		if (job.kind === 'video') {
			for (const path of job.output_paths ?? []) {
				if (!VIDEO_EXT.test(path) || live.has(path)) continue;
				live.add(path);
				items.push({
					id: `take-${job.id}`,
					label: `#${job.id} · take`,
					kind: 'video',
					path,
					thumbnailUrl: `${assetUrl(path)}#t=0.1`,
					clipId: job.clip_id ?? undefined,
				});
			}
		} else if (job.kind === 'upscale') {
			for (const path of job.output_paths ?? []) {
				if (!VIDEO_EXT.test(path) || live.has(path)) continue;
				live.add(path);
				const size = /-(\d+)x(\d+)\.mp4$/i.exec(path);
				items.push({
					id: `upscale-${job.id}`,
					label: `#${job.id} · RTX VSR${size ? ` ${size[2]}p` : ''}`,
					kind: 'video',
					path,
					thumbnailUrl: `${assetUrl(path)}#t=0.1`,
				});
			}
		}
	}
	return items;
}

export interface AssetBinSource {
	scenes: Scene[];
	characters: Character[];
	locations: Location[];
	items: Item[];
	/** Playground / Library uploads (documents are skipped). */
	uploads: Array<{ path: string; name: string; kind: string }>;
	/** Build Scene captures. */
	captures: Array<{
		file_path: string | null;
		kind: string;
		label: string | null;
	}>;
}

const AUDIO_EXT = /\.(mp3|wav|m4a|ogg|flac|aac)$/i;

/**
 * Tab "Assets": everything else a cut can be built from — character sheets,
 * location and item references, scene stills, uploads (incl. audio), captures.
 * Deduplicated by path.
 */
export function assetBinItems(source: AssetBinSource): MediaBinItem[] {
	const out: MediaBinItem[] = [];
	const seen = new Set<string>();
	const push = (item: MediaBinItem) => {
		if (seen.has(item.path)) return;
		seen.add(item.path);
		out.push(item);
	};
	const still = (id: string, label: string, path: string | null) => {
		if (path)
			push({
				id,
				label,
				kind: 'image',
				path,
				thumbnailUrl: assetUrl(path) ?? undefined,
			});
	};

	for (const c of source.characters) still(`char-${c.id}`, c.name, c.sheet_path ?? c.portrait_path);
	for (const l of source.locations) still(`loc-${l.id}`, l.name, l.reference_image_path);
	for (const i of source.items) still(`item-${i.id}`, i.name, i.reference_image_path);
	for (const s of source.scenes) {
		still(`scene-${s.id}`, (s.heading ?? '').trim() || `Scene ${s.order_index}`, s.env_image_path);
	}
	for (const up of source.uploads) {
		if (up.kind === 'document') continue;
		const kind = AUDIO_EXT.test(up.path) ? 'audio' : VIDEO_EXT.test(up.path) ? 'video' : 'image';
		push({
			id: `upload-${up.path}`,
			label: up.name || up.path.split(/[/\\]/).pop() || 'Upload',
			kind,
			path: up.path,
			thumbnailUrl:
				kind === 'video' ? `${assetUrl(up.path)}#t=0.1` : (assetUrl(up.path) ?? undefined),
		});
	}
	for (const cap of source.captures) {
		if (!cap.file_path) continue;
		const kind = cap.kind === 'video' ? 'video' : 'image';
		push({
			id: `capture-${cap.file_path}`,
			label: cap.label?.trim() || 'Blockout capture',
			kind,
			path: cap.file_path,
			thumbnailUrl:
				kind === 'video'
					? `${assetUrl(cap.file_path)}#t=0.1`
					: (assetUrl(cap.file_path) ?? undefined),
		});
	}
	return out;
}
