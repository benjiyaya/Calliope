/**
 * Typed fetch helpers for the Director Desk (`/api/shots`) + its canvas card.
 *
 * Ported from Calliope's earlier `lib/shot/api.ts` and extended for the stage
 * document (canvas-bound compositions, camera-stamped captures, canvas sync).
 */
import type { StageDocument } from './types';

export interface StageComposition {
	id: number;
	agent_session_id: number | null;
	canvas_id?: number | null;
	project_id?: number | null;
	title: string;
	capture_request_json: string | null;
	created_at: string;
	updated_at: string;
	scene: StageDocument;
	created?: boolean;
	has_scene?: boolean;
}

export interface StageCapture {
	id: number;
	composition_id: number;
	kind: 'image' | 'video';
	label: string | null;
	file_path: string | null;
	meta_json?: string | null;
	meta?: Record<string, unknown> | null;
	created_at: string;
	composition_updated_at?: string | null;
}

export interface StageCaptureRequest {
	kind?: 'image' | 'video';
	cameraId?: string;
	label?: string;
	source?: string;
}

export interface StageGateRecordResult {
	ok: boolean;
	gate: 'brief' | 'cut';
	gates: {
		brief?: { approved_at: string; source?: string; note?: string | null } | null;
		cut?: { approved_at: string; source?: string; note?: string | null } | null;
	};
}

export interface StagePatchPayload {
	title?: string;
	scene_json?: string;
	capture_request_json?: string | null;
	base_updated_at?: string;
}

export type StagePatchResult =
	| { ok: true; composition: StageComposition }
	| { ok: false; conflict: boolean; status: number; message: string; updated_at?: string };

async function jsonOrThrow<T>(resp: Response, what: string): Promise<T> {
	if (!resp.ok) {
		let detail = `${what} failed (${resp.status})`;
		try {
			const body = await resp.json();
			detail =
				typeof body?.detail === 'string'
					? body.detail
					: body?.detail?.message || body?.detail?.code || detail;
		} catch {
			/* ignore */
		}
		throw new Error(detail);
	}
	return resp.json() as Promise<T>;
}

export const stageApi = {
	async listCompositions(filter: { canvas_id?: number; project_id?: number } = {}): Promise<
		StageComposition[]
	> {
		const q = new URLSearchParams();
		if (filter.canvas_id != null) q.set('canvas_id', String(filter.canvas_id));
		if (filter.project_id != null) q.set('project_id', String(filter.project_id));
		const suffix = q.toString() ? `?${q.toString()}` : '';
		const resp = await fetch(`/api/shots${suffix}`);
		if (!resp.ok) return [];
		return resp.json();
	},

	async getComposition(compositionId: number): Promise<StageComposition> {
		return jsonOrThrow(await fetch(`/api/shots/${compositionId}`), 'Load stage');
	},

	async getBySession(sessionId: number): Promise<StageComposition> {
		return jsonOrThrow(await fetch(`/api/shots/by-session/${sessionId}`), 'Load stage');
	},

	async getByCanvas(canvasId: number): Promise<StageComposition> {
		return jsonOrThrow(await fetch(`/api/shots/by-canvas/${canvasId}`), 'Load stage');
	},

	async createComposition(payload: {
		agent_session_id?: number;
		canvas_id?: number;
		project_id?: number;
		title?: string;
		scene_json?: string;
	}): Promise<StageComposition> {
		return jsonOrThrow(
			await fetch('/api/shots', {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify(payload),
			}),
			'Create stage',
		);
	},

	/** PATCH that surfaces 409 conflicts (stale base_updated_at) instead of throwing. */
	async patchComposition(compositionId: number, payload: StagePatchPayload): Promise<StagePatchResult> {
		let resp: Response;
		try {
			resp = await fetch(`/api/shots/${compositionId}`, {
				method: 'PATCH',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify(payload),
			});
		} catch (err) {
			return {
				ok: false,
				conflict: false,
				status: 0,
				message: err instanceof Error ? err.message : 'Network error',
			};
		}
		if (resp.status === 409) {
			let updatedAt: string | undefined;
			let message = 'Stage changed on the server.';
			try {
				const body = await resp.json();
				updatedAt = body?.detail?.updated_at;
				message = body?.detail?.message || message;
			} catch {
				/* ignore */
			}
			return { ok: false, conflict: true, status: 409, message, updated_at: updatedAt };
		}
		if (!resp.ok) {
			let message = `Save failed (${resp.status})`;
			try {
				const body = await resp.json();
				message = typeof body?.detail === 'string' ? body.detail : message;
			} catch {
				/* ignore */
			}
			return { ok: false, conflict: false, status: resp.status, message };
		}
		const composition = (await resp.json()) as StageComposition;
		return { ok: true, composition };
	},

	async deleteComposition(compositionId: number): Promise<boolean> {
		const resp = await fetch(`/api/shots/${compositionId}`, { method: 'DELETE' });
		return resp.ok;
	},

	async listCaptures(compositionId: number): Promise<StageCapture[]> {
		const resp = await fetch(`/api/shots/${compositionId}/captures`);
		if (!resp.ok) return [];
		return resp.json();
	},

	async uploadCapture(
		compositionId: number,
		dataUrl: string,
		label: string,
		opts: { cameraId?: string; meta?: Record<string, unknown> } = {},
	): Promise<StageCapture | null> {
		const payload: Record<string, unknown> = { data_url: dataUrl, label };
		if (opts.cameraId) payload.camera_id = opts.cameraId;
		if (opts.meta) payload.meta_json = JSON.stringify(opts.meta);
		const resp = await fetch(`/api/shots/${compositionId}/captures`, {
			method: 'POST',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify(payload),
		});
		if (!resp.ok) return null;
		return resp.json();
	},

	async deleteCapture(compositionId: number, captureId: number): Promise<boolean> {
		const resp = await fetch(`/api/shots/${compositionId}/captures/${captureId}`, {
			method: 'DELETE',
		});
		return resp.ok;
	},

	async setCaptureRequest(compositionId: number, request: StageCaptureRequest): Promise<void> {
		await fetch(`/api/shots/${compositionId}`, {
			method: 'PATCH',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify({ capture_request_json: JSON.stringify({ source: 'ui', ...request }) }),
		});
	},

	async recordGate(
		compositionId: number,
		gate: 'brief' | 'cut',
		opts: { note?: string; source?: string } = {},
	): Promise<StageGateRecordResult> {
		const resp = await fetch(`/api/shots/${compositionId}/gates`, {
			method: 'POST',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify({ gate, note: opts.note ?? null, source: opts.source ?? 'ui' }),
		});
		return jsonOrThrow(resp, 'Gate record');
	},
};

export function fileUrlForPath(path: string | null | undefined): string | null {
	if (!path) return null;
	return `/api/file?path=${encodeURIComponent(path)}`;
}
