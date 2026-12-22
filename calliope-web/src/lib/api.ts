import type { AgentComposerPayload } from '$lib/agentComposer';
import type { EditorTimelineState } from '$lib/editor/types';
import { t } from '$lib/i18n.svelte';

const API_BASE = '';

export interface Project {
	id: number;
	title: string;
	/** Full source text. Present only on the single-project response. */
	idea: string | null;
	/**
	 * First 200 characters of the source text. The list endpoint sends this
	 * instead of `idea` so the project list does not download every novel on
	 * every page load. For a logline project it equals `idea`.
	 */
	idea_preview: string | null;
	genre: string | null;
	tone: string | null;
	target_duration: string | null;
	cover_path: string | null;
	status: string;
	/**
	 * `builtin` = the in-app generators own this project's content.
	 * `external` = authored outside Calliope via calliope-cli, so the web UI
	 * hides the buttons that would overwrite it.
	 */
	ingest_mode: string;
	created_at: string;
	updated_at: string;
	stats?: ProjectStats;
}

export interface ProjectStats {
	scene_count: number;
	character_count: number;
	asset_ready_count: number;
	asset_total_count: number;
}

export interface ProjectCreate {
	title: string;
	idea?: string;
	genre?: string;
	tone?: string;
	target_duration?: string;
}

export interface Beat {
	id: number;
	order_index: number;
	title: string;
	description: string | null;
}

export interface Character {
	id: number;
	name: string;
	role: string | null;
	age: string | null;
	appearance: string | null;
	personality: string | null;
	portrait_path: string | null;
	sheet_path: string | null;
	consistency_prompt: string | null;
}

export interface Location {
	id: number;
	name: string;
	description: string | null;
	reference_image_path: string | null;
	consistency_prompt: string | null;
}

export interface Item {
	id: number;
	name: string;
	description: string | null;
	reference_image_path: string | null;
	consistency_prompt: string | null;
}

export interface StoryData {
	project: Project;
	beats: Beat[];
	characters: Character[];
	locations: Location[];
	items: Item[];
}

/**
 * Per-call thinking mode. `default` sends nothing and leaves the server's own
 * default alone — note llama.cpp templates commonly default to `xhigh`, which
 * makes even a one-sentence formatting rewrite burn thousands of reasoning
 * tokens. Which *level strings* a model accepts is decided by its own chat
 * template, not by us: Qwen3.x templates take low|medium|xhigh and raise on
 * anything else.
 */
export type ThinkingMode = 'default' | 'off' | 'low' | 'medium' | 'high' | 'xhigh';

export interface LlmProfile {
	id: string;
	name: string;
	base_url: string;
	model: string;
	api_key: boolean;
	thinking: ThinkingMode;
	/**
	 * Context window of the served model, cached from the probe's /models
	 * metadata. 0 = never probed, or the server reports none — the backend then
	 * uses its own fallback rather than assuming a generous window.
	 */
	context_tokens: number;
}

/** One row from GET {base_url}/models, normalized across server flavours. */
export interface LlmModelInfo {
	id: string;
	/** Accepts image_url content parts (llama.cpp reports this per model). */
	vision: boolean;
	modalities: string[];
	/** --ctx-size, when the server reports it. */
	ctx: number | null;
	/** Server-side default effort, e.g. `xhigh`. Null = unknown or disabled. */
	reasoning_effort: string | null;
	reasoning_disabled: boolean;
	/** Speculative decoding backend, e.g. `draft-mtp`. */
	speculative: string | null;
	/** llama.cpp load state: `unloaded` | `loading` | `loaded`. */
	loaded: string | null;
}

export interface LlmServerInfo {
	role?: string;
	build_info?: string;
	max_instances?: number;
	models_autoload?: boolean;
	model_alias?: string;
}

export interface LlmModelsResponse {
	ok: boolean;
	models: LlmModelInfo[];
	models_url: string | null;
	server: LlmServerInfo | null;
	error: string | null;
}

export interface LlmTestResponse extends LlmModelsResponse {
	/** The model list was fetched at all — false means the endpoint is down. */
	reachable: boolean;
	model: string;
	/** null = the server does not implement model listing. */
	model_found: boolean | null;
	available_models: string[];
	thinking: ThinkingMode;
	thinking_sent: Record<string, unknown>;
	chat_ok: boolean;
	latency_ms: number | null;
	first_token_ms: number | null;
	content: string | null;
	reasoning_chars: number;
	reasoning_preview: string | null;
	usage: Record<string, unknown> | null;
}

export interface Settings {
	host: string;
	port: number;
	data_dir: string;
	assets_dir: string;
	agent_workspace_dir: string;
	db_name: string;
	llm_base_url: string;
	llm_model: string;
	llm_api_key: boolean;
	llm_profiles: LlmProfile[];
	llm_active_id: string | null;
	comfyui_base_url: string;
	comfy_api_base_url: string;
	/** True when a Comfy API key is saved. The key itself is never sent to the browser. */
	comfy_api_key: boolean;
	/** Master switch for the Comfy API provider (Router choices in Project / Agent). */
	comfy_router_enabled: boolean;
	queue_concurrency: number;
	queue_poll_interval_sec: number;
	queue_poll_timeout_sec: number;
	queue_max_retries: number;
	agent_max_steps: number;
	agent_hardening_prompt: string;
	agent_history_char_budget: number;
	/** Fraction of the context window the trimmed history may occupy. */
	agent_history_token_share: number;
	/** Server-computed char ceiling actually in force (override or derived). */
	agent_history_char_budget_effective: number;
	/** Context window of the serving model, from the probe or the fallback. */
	context_window_tokens: number;
	llm_context_tokens: number;
	llm_context_fallback_tokens: number;
	llm_chars_per_token: number;
	llm_max_output_tokens: number;
	agent_llm_assignments: Record<string, string | null>;
	agent_shell_enabled: boolean;
	/** Attach reference images/frames to the H3 prompt rewrite (slow on local vision models). */
	h3_rewrite_vision: boolean;
	dry_run: boolean;
}

import type {
	Job,
	Scene,
	SceneVideoSettings,
	Clip,
	Workflow,
	ComfyDynamicInput,
	ComfyDynamicOutput,
} from './comfy/types';
export type { Job, Scene, SceneVideoSettings, Clip, Workflow, ComfyDynamicInput, ComfyDynamicOutput };

async function api<T>(path: string, init?: RequestInit): Promise<T> {
	const res = await fetch(`${API_BASE}${path}`, {
		...init,
		headers: {
			'Content-Type': 'application/json',
			...init?.headers,
		},
	});
	if (!res.ok) {
		const body = await res.text().catch(() => t('api.unknownError'));
		throw new Error(`${res.status}: ${body}`);
	}
	return res.json() as Promise<T>;
}

/** Multipart variant of api() — FormData sets its own Content-Type boundary. */
async function apiUpload<T>(path: string, form: FormData): Promise<T> {
	const res = await fetch(`${API_BASE}${path}`, { method: 'POST', body: form });
	if (!res.ok) {
		const body = await res.text().catch(() => t('api.unknownError'));
		throw new Error(`${res.status}: ${body}`);
	}
	return res.json() as Promise<T>;
}

export function assetUrl(path: string | null | undefined): string | null {
	if (!path) return null;
	return `/api/file?path=${encodeURIComponent(path)}`;
}

export const projects = {
	list: () => api<Project[]>('/api/projects'),
	create: (payload: ProjectCreate) =>
		api<Project>('/api/projects', { method: 'POST', body: JSON.stringify(payload) }),
	get: (id: number) => api<Project & { stats: ProjectStats }>(`/api/projects/${id}`),
	update: (id: number, payload: Partial<ProjectCreate & { status?: string; cover_path?: string | null }>) =>
		api<Project>(`/api/projects/${id}`, { method: 'PATCH', body: JSON.stringify(payload) }),
	delete: (id: number) => api<{ ok: boolean }>(`/api/projects/${id}`, { method: 'DELETE' }),
	getStory: (id: number) => api<StoryData>(`/api/projects/${id}/story`),
	createCharacter: (
		projectId: number,
		payload: {
			name: string;
			role?: string;
			age?: string;
			appearance?: string;
			personality?: string;
			consistency_prompt?: string;
		},
	) =>
		api<Character>(`/api/projects/${projectId}/characters`, {
			method: 'POST',
			body: JSON.stringify(payload),
		}),
	createLocation: (projectId: number, payload: { name: string; description?: string }) =>
		api<Location>(`/api/projects/${projectId}/locations`, {
			method: 'POST',
			body: JSON.stringify(payload),
		}),
	createItem: (projectId: number, payload: { name: string; description?: string }) =>
		api<Item>(`/api/projects/${projectId}/items`, {
			method: 'POST',
			body: JSON.stringify(payload),
		}),
	updateBeat: (projectId: number, beatId: number, payload: Partial<Beat>) =>
		api<Beat>(`/api/projects/${projectId}/beats/${beatId}`, {
			method: 'PATCH',
			body: JSON.stringify(payload),
		}),
	updateCharacter: (projectId: number, characterId: number, payload: Partial<Character>) =>
		api<Character>(`/api/projects/${projectId}/characters/${characterId}`, {
			method: 'PATCH',
			body: JSON.stringify(payload),
		}),
	updateLocation: (projectId: number, locationId: number, payload: Partial<Location>) =>
		api<Location>(`/api/projects/${projectId}/locations/${locationId}`, {
			method: 'PATCH',
			body: JSON.stringify(payload),
		}),
	updateItem: (projectId: number, itemId: number, payload: Partial<Item>) =>
		api<Item>(`/api/projects/${projectId}/items/${itemId}`, {
			method: 'PATCH',
			body: JSON.stringify(payload),
		}),
	deleteBeat: (projectId: number, beatId: number) =>
		api<{ ok: boolean }>(`/api/projects/${projectId}/beats/${beatId}`, { method: 'DELETE' }),
	deleteCharacter: (projectId: number, characterId: number) =>
		api<{ ok: boolean }>(`/api/projects/${projectId}/characters/${characterId}`, {
			method: 'DELETE',
		}),
	deleteLocation: (projectId: number, locationId: number) =>
		api<{ ok: boolean }>(`/api/projects/${projectId}/locations/${locationId}`, {
			method: 'DELETE',
		}),
	deleteItem: (projectId: number, itemId: number) =>
		api<{ ok: boolean }>(`/api/projects/${projectId}/items/${itemId}`, {
			method: 'DELETE',
		}),
	getScenes: (id: number) =>
		api<{ scenes: Scene[]; estimated_duration_sec: number }>(`/api/projects/${id}/scenes`),
	updateScene: (projectId: number, sceneId: number, payload: Record<string, unknown>) =>
		api<Scene>(`/api/projects/${projectId}/scenes/${sceneId}`, {
			method: 'PATCH',
			body: JSON.stringify(payload),
		}),
	createScene: (projectId: number, payload: Record<string, unknown>) =>
		api<Scene>(`/api/projects/${projectId}/scenes`, {
			method: 'POST',
			body: JSON.stringify(payload),
		}),
	deleteScene: (projectId: number, sceneId: number) =>
		api<{ ok: boolean }>(`/api/projects/${projectId}/scenes/${sceneId}`, { method: 'DELETE' }),
	reorderScenes: (projectId: number, sceneIds: number[]) =>
		api<{ scenes: Scene[] }>(`/api/projects/${projectId}/scenes/reorder`, {
			method: 'POST',
			body: JSON.stringify({ scene_ids: sceneIds }),
		}),
	createClip: (projectId: number, sceneId: number, payload: Record<string, unknown>) =>
		api<Clip>(`/api/projects/${projectId}/scenes/${sceneId}/clips`, {
			method: 'POST',
			body: JSON.stringify(payload),
		}),
	updateClip: (projectId: number, clipId: number, payload: Record<string, unknown>) =>
		api<Clip>(`/api/projects/${projectId}/clips/${clipId}`, {
			method: 'PATCH',
			body: JSON.stringify(payload),
		}),
	deleteClip: (projectId: number, clipId: number) =>
		api<{ ok: boolean }>(`/api/projects/${projectId}/clips/${clipId}`, { method: 'DELETE' }),
	reorderClips: (projectId: number, sceneId: number, clipIds: number[]) =>
		api<{ ok: boolean }>(`/api/projects/${projectId}/scenes/${sceneId}/clips/reorder`, {
			method: 'POST',
			body: JSON.stringify({ clip_ids: clipIds }),
		}),
	expandClips: (
		projectId: number,
		payload: { scene_ids?: number[]; all?: boolean; guidance?: string } = {},
	) =>
		api<{
			ok: boolean;
			scenes: Array<{ scene_id: number; clip_count: number; total_duration_sec: number }>;
			total_clips: number;
		}>(`/api/projects/${projectId}/expand-clips`, {
			method: 'POST',
			body: JSON.stringify(payload),
		}),
	generateAssets: (
		id: number,
		payload: {
			missing_only?: boolean;
			character_ids?: number[];
			location_ids?: number[];
			item_ids?: number[];
			workflow_id?: number;
			input_values?: Record<string, unknown>;
			asset_target?: 'sheet';
			prompt?: string;
			router_model?: string;
		} = {},
	) =>
		api<{ ok: boolean; jobs: Job[] }>(`/api/projects/${id}/generate-assets`, {
			method: 'POST',
			body: JSON.stringify(payload),
		}),
	getAssets: (id: number) =>
		api<{ characters: Character[]; locations: Location[]; items: Item[] }>(
			`/api/projects/${id}/assets`,
		),
};

export const settings = {
	get: () => api<Settings>('/api/settings'),
	update: (payload: Record<string, unknown>) =>
		api<Settings>('/api/settings', { method: 'POST', body: JSON.stringify(payload) }),
	/**
	 * List the models an endpoint serves. `api_key` is only sent when the form
	 * holds an unsaved draft; otherwise the backend falls back to the key saved
	 * on `profile_id`. Pure metadata — llama.cpp answers without loading a model.
	 */
	llmModels: (payload: { profile_id?: string; base_url: string; api_key?: string }) =>
		api<LlmModelsResponse>('/api/settings/llm/models', {
			method: 'POST',
			body: JSON.stringify(payload),
		}),
	/**
	 * Connectivity check: lists models, then sends one short completion with the
	 * profile's thinking setting applied. Loads the model on a cold endpoint, so
	 * pass a generous `timeout`.
	 */
	llmTest: (payload: {
		profile_id?: string;
		base_url: string;
		model: string;
		api_key?: string;
		thinking?: ThinkingMode;
		timeout?: number;
	}) =>
		api<LlmTestResponse>('/api/settings/llm/test', {
			method: 'POST',
			body: JSON.stringify(payload),
		}),
};

export const workflows = {
	list: () => api<Workflow[]>('/api/workflows'),
	analyze: (workflow_json: Record<string, unknown>) =>
		api<{
			inputs: ComfyDynamicInput[];
			outputs: ComfyDynamicOutput[];
			suggested_profile?: string;
		}>('/api/workflows/analyze', {
			method: 'POST',
			body: JSON.stringify({ workflow_json }),
		}),
	reanalyze: (id: number) =>
		api<Workflow>(`/api/workflows/${id}/reanalyze`, { method: 'POST' }),
	create: (payload: {
		name: string;
		kind: 'image' | 'video';
		workflow_json: Record<string, unknown>;
		description?: string;
		prompt_profile?: string;
		strict_mode?: boolean;
	}) => api<Workflow>('/api/workflows', { method: 'POST', body: JSON.stringify(payload) }),
	update: (
		id: number,
		payload: Partial<{
			name: string;
			kind: string;
			is_enabled: boolean;
			strict_mode: boolean;
			description: string;
			prompt_profile: string;
		}>,
	) => api<Workflow>(`/api/workflows/${id}`, { method: 'PATCH', body: JSON.stringify(payload) }),
	delete: (id: number) => api<{ ok: boolean }>(`/api/workflows/${id}`, { method: 'DELETE' }),
	get: (id: number) => api<Workflow>(`/api/workflows/${id}`),
};

export const jobsApi = {
	list: (projectId?: number) =>
		api<Job[]>(`/api/jobs${projectId != null ? `?project_id=${projectId}` : ''}`),
	retry: (id: number) => api<Job>(`/api/jobs/${id}/retry`, { method: 'POST' }),
	cancel: (id: number) => api<{ ok: boolean }>(`/api/jobs/${id}/cancel`, { method: 'POST' }),
	pause: () => api<{ ok: boolean; paused: boolean }>('/api/jobs/pause', { method: 'POST' }),
	resume: () => api<{ ok: boolean; paused: boolean }>('/api/jobs/resume', { method: 'POST' }),
	queueStatus: () => api<{ paused: boolean }>('/api/jobs/queue-status'),
	generateVideos: (
		projectId: number,
		payload: {
			scene_ids?: number[];
			clip_ids?: number[];
			workflow_id?: number;
			input_values?: Record<string, unknown>;
			prompts?: Record<string, string>;
			router_model?: string;
			router_images?: { path: string; name: string }[];
			duration_sec?: number;
		} = {},
	) =>
		api<{ ok: boolean; jobs: Job[] }>(`/api/jobs/projects/${projectId}/generate-videos`, {
			method: 'POST',
			body: JSON.stringify(payload),
		}),
	previewPrompt: (
		projectId: number,
		payload: {
			clip_id?: number;
			scene_id?: number;
			workflow_id?: number;
			input_values?: Record<string, unknown>;
			force?: boolean;
		},
	) =>
		api<{
			prompt: string;
			profile: string;
			from_draft: boolean;
			based_on: string;
			critic?: { ok: boolean; notes: string[] };
		}>(`/api/jobs/projects/${projectId}/preview-prompt`, {
			method: 'POST',
			body: JSON.stringify(payload),
		}),
	/**
	 * Compile H3 prompts without queueing a render. One call covers both
	 * "recompile this shot" (clip_ids: [id]) and "fill the gaps"
	 * (only_missing: true). Prompts are saved, so the Generate that follows
	 * spends no LLM call at all.
	 */
	batchPrompt: (
		projectId: number,
		payload: {
			clip_ids?: number[];
			workflow_id?: number;
			input_values?: Record<string, unknown>;
			force?: boolean;
			only_missing?: boolean;
			save?: boolean;
		},
	) =>
		api<{
			results: {
				clip_id: number;
				label: string;
				ok: boolean;
				prompt?: string;
				profile?: string;
				from_draft?: boolean;
				saved?: boolean;
				error?: string;
			}[];
			skipped: number;
			total: number;
			endpoint_dead: boolean;
			compiled: number;
			failed: number;
		}>(`/api/jobs/projects/${projectId}/batch-prompt`, {
			method: 'POST',
			body: JSON.stringify(payload),
		}),
	/**
	 * Export the film. `source` picks the cut: "timeline" renders the saved
	 * video-editor cut (or its auto-seed), "auto" is the legacy stitch over the
	 * clips table; omitted = timeline when a saved cut exists, auto otherwise.
	 */
	exportFilm: (projectId: number, payload: { source?: TimelineSource } = {}) =>
		api<{ ok: boolean; job: Job }>(`/api/jobs/projects/${projectId}/export`, {
			method: 'POST',
			body: JSON.stringify(payload),
		}),
	/** Native RTX VSR availability on this machine (nvidia-vfx + CuPy + GPU). */
	upscaleCapabilities: (refresh = false) =>
		api<UpscaleCapabilities>(
			`/api/jobs/upscale/capabilities${refresh ? '?refresh=true' : ''}`,
		),
	get: (id: number) => api<Job>(`/api/jobs/${id}`),
	/** Queue one video file for native RTX VSR upscaling (standalone asset job). */
	upscale: (projectId: number, payload: UpscaleStartPayload) =>
		api<{ ok: boolean; job: Job }>(`/api/jobs/projects/${projectId}/upscale`, {
			method: 'POST',
			body: JSON.stringify(payload),
		}),
};

export interface UpscaleCapabilities {
	ok?: boolean;
	available: boolean;
	reason?: string;
	device?: string;
	sdk?: string;
	max_edge?: number;
	quality?: string[];
}

export interface UpscaleStartPayload {
	asset_path: string;
	scale?: number;
	target_width?: number;
	target_height?: number;
	quality?: 'low' | 'medium' | 'high' | 'ultra';
	clean_source?: boolean;
	strength?: number;
	clip_id?: number;
}

// ── Project timeline (the video editor's cut) ────────────────────────────

export type TimelineSource = 'timeline' | 'auto';

export interface TimelineProbe {
	exists: boolean;
	durationSec?: number;
	videoDurationSec?: number;
	hasAudio?: boolean;
	hasVideo?: boolean;
	fps?: number;
	width?: number;
	height?: number;
	/** Set when the file exists but ffprobe could not read it. */
	error?: string;
}

export interface TimelineResponse {
	timeline: EditorTimelineState;
	/** Optimistic-concurrency token — echo it back as `base_updated_at`. */
	updated_at: string | null;
	/** False when this is the auto-seed of a project that never opened the editor. */
	persisted: boolean;
}

export const timelineApi = {
	get: (projectId: number) => api<TimelineResponse>(`/api/projects/${projectId}/timeline`),
	/** Save the whole document. Rejects with "409: …" when `baseUpdatedAt` is stale. */
	save: (projectId: number, timeline: EditorTimelineState, baseUpdatedAt: string | null) =>
		api<{ ok: boolean; updated_at: string; timeline: EditorTimelineState }>(
			`/api/projects/${projectId}/timeline`,
			{ method: 'PUT', body: JSON.stringify({ timeline, base_updated_at: baseUpdatedAt }) },
		),
	/** Drop the saved cut; the project goes back to exporting the auto-seed. */
	reset: (projectId: number) =>
		api<TimelineResponse>(`/api/projects/${projectId}/timeline`, { method: 'DELETE' }),
	/** Batch ffprobe — one round trip for every clip's real duration. */
	probe: (projectId: number, paths: string[]) =>
		api<{ media: Record<string, TimelineProbe> }>(
			`/api/projects/${projectId}/timeline/probe`,
			{ method: 'POST', body: JSON.stringify({ paths }) },
		),
};

export type PlaygroundAttachTarget = 'character_sheet' | 'location' | 'item' | 'scene';

export type UploadKind = 'image' | 'video' | 'audio' | 'document' | 'model';

export interface PlaygroundUpload {
	ok: boolean;
	path: string;
	name: string;
	kind: UploadKind;
}

export interface PlaygroundUploadListItem {
	name: string;
	path: string;
	kind: UploadKind;
	size: number;
	mtime: string;
}

export const playgroundApi = {
	project: () => api<Project>('/api/playground/project'),
	jobs: () => api<Job[]>('/api/playground/jobs'),
	generate: (payload: { workflow_id: number; input_values?: Record<string, unknown> }) =>
		api<{ ok: boolean; job: Job }>('/api/playground/generate', {
			method: 'POST',
			body: JSON.stringify(payload),
		}),
	upload: (file: File) => {
		const form = new FormData();
		form.append('file', file);
		return apiUpload<PlaygroundUpload>('/api/playground/uploads', form);
	},
	listUploads: () => api<PlaygroundUploadListItem[]>('/api/playground/uploads'),
	deleteJob: (jobId: number) =>
		api<{ ok: boolean; job_id: number; deleted_files: string[]; missing_files: string[] }>(
			`/api/playground/jobs/${jobId}`,
			{ method: 'DELETE' },
		),
	attach: (payload: {
		path: string;
		project_id: number;
		target: PlaygroundAttachTarget;
		character_id?: number;
		location_id?: number;
		item_id?: number;
		scene_id?: number;
		name?: string;
	}) =>
		api<{ ok: boolean; path: string; target: string; project_id: number; item_id?: number }>(
			'/api/playground/attach',
			{ method: 'POST', body: JSON.stringify(payload) },
		),
};

// ── Asset Library (unlinked Playground media) ───────────────────────────

export interface LibraryMediaItem {
	path: string;
	name: string;
	kind: 'image' | 'video';
	size: number;
	mtime: string;
}

export interface LibraryDeleteResult {
	path: string;
	status: 'deleted' | 'kept';
	reason?: string;
}

export const libraryApi = {
	list: () => api<LibraryMediaItem[]>('/api/library/media'),
	deleteMany: (paths: string[]) =>
		api<{
			ok: boolean;
			deleted: string[];
			results: LibraryDeleteResult[];
		}>('/api/library/media', { method: 'DELETE', body: JSON.stringify({ paths }) }),
};

// ── Agents (agentic harness) ────────────────────────────────────────────

export interface AgentSession {
	id: number;
	project_id: number | null;
	title: string;
	status: 'idle' | 'running' | 'error';
	/** WHERE the session was born: 'chat' (AI Canvas) or 'scene' (Build Scene rail). */
	origin: 'chat' | 'scene';
	created_at: string;
	updated_at: string;
	running?: boolean;
	project?: { id: number; title: string; status: string } | null;
}

export interface AgentMessage {
	id: number;
	session_id: number;
	role: 'user' | 'assistant' | 'tool' | 'system';
	content: string;
	agent_name?: string | null;
	tool_name?: string | null;
	tool_args?: Record<string, unknown> | null;
	tool_result?: unknown;
	status?: string | null;
	reasoning?: string | null;
	created_at: string;
	mentions?: AgentComposerPayload['mentions'];
	attachments?: AgentComposerPayload['attachments'];
}

export interface AgentTask {
	role: string;
	goal: string;
	status: 'pending' | 'running' | 'done' | 'verified' | 'failed' | 'skipped';
	index?: number;
}

export interface AgentPlan {
	tasks: AgentTask[];
	note?: string | null;
}

export const agentApi = {
	listSessions: (projectId?: number) =>
		api<AgentSession[]>(
			`/api/agent/sessions${projectId != null ? `?project_id=${projectId}` : ''}`,
		),
	listSceneSessions: () => api<AgentSession[]>('/api/agent/sessions?origin=scene'),
	listLinkableProjects: () =>
		api<{ id: number; title: string; status: string }[]>('/api/agent/projects'),
	createSession: (payload: { title?: string; project_id?: number | null; origin?: 'chat' | 'scene' }) =>
		api<AgentSession>('/api/agent/sessions', {
			method: 'POST',
			body: JSON.stringify(payload),
		}),
	getSession: (id: number) =>
		api<AgentSession & { messages: AgentMessage[]; plan?: AgentPlan | null }>(
			`/api/agent/sessions/${id}`,
		),
	patchSession: (
		id: number,
		payload: { title?: string; project_id?: number | null; unlink?: boolean },
	) =>
		api<AgentSession>(`/api/agent/sessions/${id}`, {
			method: 'PATCH',
			body: JSON.stringify(payload),
		}),
	deleteSession: (id: number) =>
		api<{ ok: boolean }>(`/api/agent/sessions/${id}`, { method: 'DELETE' }),
	postMessage: (id: number, payload: AgentComposerPayload | string) => {
		const body =
			typeof payload === 'string'
				? { content: payload, mentions: [], attachments: [] }
				: payload;
		return api<{ ok: boolean; steered?: boolean; message: AgentMessage }>(`/api/agent/sessions/${id}/messages`, {
			method: 'POST',
			body: JSON.stringify(body),
		});
	},
	cancel: (id: number) =>
		api<{ ok: boolean }>(`/api/agent/sessions/${id}/cancel`, { method: 'POST' }),
	confirmReview: (
		id: number,
		payload: {
			kind: 'image' | 'video' | 'canvas';
			items: {
				id: number;
				entity: 'character' | 'location' | 'item' | 'clip' | 'canvas_node';
				prompt: string;
			}[];
		},
	) =>
		api<{ ok: boolean; jobs: { id: number }[] }>(`/api/agent/sessions/${id}/reviews/confirm`, {
			method: 'POST',
			body: JSON.stringify(payload),
		}),
	listSkills: () =>
		api<{ name: string; description: string; version: string; tags: string[]; dir: string }[]>(
			'/api/agent/skills',
		),
	listMemories: () =>
		api<
			{
				id: number;
				scope: 'global' | 'project';
				project_id: number | null;
				project_title: string | null;
				content: string;
				kind: string;
				source: string;
				use_count: number;
				created_at: string;
			}[]
		>('/api/agent/memories'),
	addMemory: (payload: {
		content: string;
		scope: 'global' | 'project';
		project_id?: number | null;
		kind?: string;
	}) =>
		api<{ ok: boolean; id: number }>('/api/agent/memories', {
			method: 'POST',
			body: JSON.stringify(payload),
		}),
	deleteMemory: (id: number) =>
		api<{ ok: boolean }>(`/api/agent/memories/${id}`, { method: 'DELETE' }),
	skillsPath: () => api<{ path: string }>('/api/agent/skills/path'),
	skillFiles: (name: string) => api<{ skill: string; files: string[] }>(`/api/agent/skills/${encodeURIComponent(name)}/files`),
	readSkillFile: (name: string, path: string) =>
		api<{ ok: boolean; content: string; truncated: boolean }>(
			`/api/agent/skills/${encodeURIComponent(name)}/file?path=${encodeURIComponent(path)}`,
		),
};

export interface CanvasInfo {
	id: number;
	title: string;
	project_id: number | null;
	agent_session_id: number | null;
	updated_at: string;
}

export interface CanvasNode {
	id: number;
	canvas_id: number;
	type: 'entity' | 'image' | 'video' | 'text' | 'workflow';
	title: string | null;
	x: number;
	y: number;
	width: number | null;
	height: number | null;
	workflow_id: number | null;
	artifact_path: string | null;
	job_id: number | null;
	status: string;
	input_values_json: string;
	entity_type: string | null;
	entity_id: number | null;
}

export interface CanvasEdge {
	id: number;
	canvas_id: number;
	src_node_id: number;
	dst_node_id: number;
	kind: 'data' | 'link';
	label: string | null;
	dst_role: string | null;
	dst_comfy_node_id: string | null;
}

export interface CanvasGraph {
	canvas: CanvasInfo & {
		project?: { id: number; title: string } | null;
		viewport_json?: string | null;
	};
	nodes: CanvasNode[];
	edges: CanvasEdge[];
}

export const canvasApi = {
	list: () => api<CanvasInfo[]>('/api/canvas'),
	ensureForProject: (projectId: number, title?: string) =>
		api<CanvasGraph>('/api/canvas', {
			method: 'POST',
			body: JSON.stringify({ project_id: projectId, ...(title ? { title } : {}) }),
		}),
	ensureForSession: (sessionId: number) =>
		api<CanvasGraph>('/api/canvas', {
			method: 'POST',
			body: JSON.stringify({ agent_session_id: sessionId }),
		}),
	get: (id: number) => api<CanvasGraph>(`/api/canvas/${id}`),
	patchCanvas: (id: number, payload: { title?: string; viewport_json?: string }) =>
		api<CanvasInfo & { project?: { id: number; title: string } | null; viewport_json?: string | null }>(
			`/api/canvas/${id}`,
			{
				method: 'PATCH',
				body: JSON.stringify(payload),
			},
		),
	patchNode: (
		canvasId: number,
		nodeId: number,
		payload: {
			x?: number;
			y?: number;
			title?: string;
			input_values_json?: string;
			status?: string;
			job_id?: number;
			artifact_path?: string;
		},
	) =>
		api<CanvasNode>(`/api/canvas/${canvasId}/nodes/${nodeId}`, {
			method: 'PATCH',
			body: JSON.stringify(payload),
		}),
	createNode: (
		canvasId: number,
		payload: {
			type: 'workflow' | 'image' | 'video' | 'entity';
			title?: string;
			x?: number;
			y?: number;
			workflow_id?: number;
			artifact_path?: string;
			job_id?: number;
			status?: string;
			input_values_json?: string;
			entity_type?: string;
			entity_id?: number;
		},
	) =>
		api<CanvasNode>(`/api/canvas/${canvasId}/nodes`, {
			method: 'POST',
			body: JSON.stringify(payload),
		}),
	deleteNode: (canvasId: number, nodeId: number) =>
		api<{ ok: boolean; file_deleted?: boolean; reason?: string | null }>(
			`/api/canvas/${canvasId}/nodes/${nodeId}`,
			{ method: 'DELETE' },
		),
	tidy: (canvasId: number) =>
		api<{ ok: boolean; moved: number }>(`/api/canvas/${canvasId}/tidy`, { method: 'POST' }),
	runNode: (canvasId: number, nodeId: number, prompt?: string) =>
		api<{ ok: boolean; job: { id: number } }>(
			`/api/canvas/${canvasId}/nodes/${nodeId}/run`,
			{
				method: 'POST',
				...(prompt && prompt.trim() ? { body: JSON.stringify({ prompt }) } : {}),
			},
		),
	regenerate: (canvasId: number, nodeId: number, prompt: string) =>
		api<{ ok: boolean; job: { id: number } }>(
			`/api/canvas/${canvasId}/nodes/${nodeId}/regenerate`,
			{ method: 'POST', body: JSON.stringify({ prompt }) },
		),
	createEdge: (
		canvasId: number,
		payload: {
			src_node_id: number;
			dst_node_id: number;
			kind: 'data' | 'link';
			label?: string;
			dst_role?: string;
			dst_comfy_node_id?: string;
		},
	) =>
		api<CanvasEdge>(`/api/canvas/${canvasId}/edges`, {
			method: 'POST',
			body: JSON.stringify(payload),
		}),
	patchEdge: (canvasId: number, edgeId: number, payload: { label: string }) =>
		api<CanvasEdge>(`/api/canvas/${canvasId}/edges/${edgeId}`, {
			method: 'PATCH',
			body: JSON.stringify(payload),
		}),
	deleteEdge: (canvasId: number, edgeId: number) =>
		api<{ ok: boolean }>(`/api/canvas/${canvasId}/edges/${edgeId}`, { method: 'DELETE' }),
	duplicateNode: (canvasId: number, nodeId: number) =>
		api<CanvasNode>(`/api/canvas/${canvasId}/nodes/duplicate`, {
			method: 'POST',
			body: JSON.stringify({ node_id: nodeId }),
		}),
};
