/**
 * Canvas graph helpers extracted from the canvas page: node/edge projection
 * (media lookup, job prompt, reference extraction), flow-id helpers, stored
 * edge projection (the semantic edge data shape) and viewport persistence.
 * Keep this module framework-free apart from the `$state` viewport helper.
 */
import type { Edge, Viewport } from '@xyflow/svelte';
import { storageGet, storageSet } from '$lib/storage';
import { assetUrl, type CanvasEdge, type Character, type CanvasNode, type Item, type Job, type Location, type Scene } from '$lib/api';

export const EDGE_ROLES = ['prompt', 'character', 'location', 'image', 'negative', 'audio', 'video'] as const;
export type EdgeRole = (typeof EDGE_ROLES)[number];

export function mediaFor(
	node: CanvasNode,
	characters: Character[],
	locations: Location[],
	items: Item[],
	scenes: Scene[],
): { imagePath: string | null; videoPath: string | null } {
	if (node.entity_type === 'character') {
		const c = characters.find((x) => x.id === node.entity_id);
		return { imagePath: c?.sheet_path ?? c?.portrait_path ?? null, videoPath: null };
	}
	if (node.entity_type === 'location') {
		const l = locations.find((x) => x.id === node.entity_id);
		return { imagePath: l?.reference_image_path ?? null, videoPath: null };
	}
	if (node.entity_type === 'item') {
		const i = items.find((x) => x.id === node.entity_id);
		return { imagePath: i?.reference_image_path ?? null, videoPath: null };
	}
	if (node.entity_type === 'scene') {
		const s = scenes.find((x) => x.id === node.entity_id);
		return { imagePath: s?.env_image_path ?? null, videoPath: null };
	}
	if (node.entity_type === 'clip') {
		for (const s of scenes) {
			const clip = (s.clips ?? []).find((c) => c.id === node.entity_id);
			if (!clip) continue;
			const video = clip.clip_path && /\.(mp4|webm)$/i.test(clip.clip_path) ? clip.clip_path : null;
			return { imagePath: null, videoPath: video };
		}
	}
	return { imagePath: null, videoPath: null };
}

export function longestText(values: Record<string, unknown> | null | undefined): string {
	if (!values) return '';
	const strings = Object.values(values).filter(
		(value): value is string => typeof value === 'string' && value.trim().length > 0,
	);
	strings.sort((a, b) => b.length - a.length);
	return strings[0] ?? '';
}

export interface MediaRef {
	kind: 'image' | 'audio' | 'video';
	url: string;
	name: string;
	path?: string;
}

export function mediaRefs(values: Record<string, unknown> | null | undefined): MediaRef[] {
	const out: MediaRef[] = [];
	if (!values) return out;
	const visit = (value: unknown) => {
		if (typeof value === 'string') {
			const lower = value.toLowerCase();
			const kind = /\.(mp4|webm|mov)$/.test(lower)
				? 'video'
				: /\.(mp3|wav|m4a|ogg|flac|aac)$/.test(lower)
					? 'audio'
					: /\.(png|jpe?g|webp|gif)$/.test(lower)
						? 'image'
						: null;
			const url = kind ? assetUrl(value) : null;
			if (kind && url) {
				out.push({ kind, url, name: value.split(/[/\\]/).pop() ?? value, path: value });
			}
			return;
		}
		if (Array.isArray(value)) value.forEach(visit);
		else if (value && typeof value === 'object') {
			Object.values(value as Record<string, unknown>).forEach(visit);
		}
	};
	Object.values(values).forEach(visit);
	return out;
}

export function jobPrompt(job: Job | undefined): { prompt: string; workflowId: number | null } {
	const payload = job?.payload ?? {};
	const typed = typeof payload.prompt === 'string' ? payload.prompt.trim() : '';
	const values =
		payload.input_values && typeof payload.input_values === 'object'
			? (payload.input_values as Record<string, unknown>)
			: null;
	return {
		prompt: typed || longestText(values),
		workflowId: job?.workflow_id ?? null,
	};
}

export function flowNodeId(id: string): number | null {
	const n = Number(id.replace(/^cn-/, ''));
	return Number.isFinite(n) && n > 0 ? n : null;
}

/** Stored canvas edges (data + link) as semantic flow edges. Edge ids carry
 * the DB id for deletion; node links carry role/label in data. The optional
 * onDelete callback powers the label chip's hover × button. */
export function storedFlowEdges(
	rows: CanvasEdge[],
	onDelete?: (edge: CanvasEdge) => void,
): Edge[] {
	return rows.map((e) => ({
		id: `stored-${e.id}`,
		source: `cn-${e.src_node_id}`,
		target: `cn-${e.dst_node_id}`,
		sourceHandle: 'asset',
		targetHandle: 'in',
		type: 'semantic',
		data: {
			storedEdgeId: e.id,
			edgeKind: e.kind,
			dstRole: e.dst_role ?? '',
			label: e.label ?? '',
			onDelete: onDelete ? () => onDelete(e) : undefined,
		},
		deletable: true,
		selectable: true,
	}));
}

export function validViewport(v: unknown): v is Viewport {
	const p = v as Viewport | null;
	return (
		!!p &&
		typeof p.x === 'number' &&
		Number.isFinite(p.x) &&
		typeof p.y === 'number' &&
		Number.isFinite(p.y) &&
		typeof p.zoom === 'number' &&
		Number.isFinite(p.zoom) &&
		p.zoom > 0
	);
}

export function viewportLocalStorageKey(canvasId: number): string {
	return `calliope.canvas.viewport.${canvasId}`;
}

export function loadStoredViewport(canvasId: number): Viewport | null {
	const raw = storageGet(viewportLocalStorageKey(canvasId));
	if (raw == null) return null;
	try {
		const parsed = JSON.parse(raw) as Viewport;
		return validViewport(parsed) ? parsed : null;
	} catch {
		return null;
	}
}

export function saveStoredViewport(canvasId: number, viewport: Viewport): void {
	storageSet(viewportLocalStorageKey(canvasId), JSON.stringify(viewport));
}
