export type ComfyInputKind =
	| 'text'
	| 'textarea'
	| 'number'
	| 'boolean'
	| 'image'
	| 'image_url'
	| 'audio'
	| 'video'
	| 'latent';
export type ComfyOutputKind = 'image' | 'video' | 'latent' | 'other';

export interface ComfyDynamicInput {
	nodeId: string;
	label: string;
	/** Role from title tag, e.g. (Input:prompt) → "prompt". Null for plain (Input). */
	role?: string | null;
	kind: ComfyInputKind;
	defaultValue?: string | number | boolean;
	required: boolean;
}

export interface ComfyDynamicOutput {
	nodeId: string;
	label: string;
	/** Role from title tag, e.g. (Output:image) → "image". */
	role?: string | null;
	kind: ComfyOutputKind;
}

export interface WorkflowNode {
	class_type: string;
	inputs: Record<string, unknown>;
	_meta?: { title?: string };
}

export interface Workflow {
	id: number;
	name: string;
	kind: 'image' | 'video';
	workflow_json: Record<string, WorkflowNode>;
	input_schema: ComfyDynamicInput[];
	output_schema: ComfyDynamicOutput[];
	description: string | null;
	prompt_profile: string;
	is_enabled: boolean;
	strict_mode: boolean;
}

export interface Job {
	id: number;
	project_id: number;
	scene_id: number | null;
	/** Render unit — video jobs are clip jobs (scene_id stays for grouping). */
	clip_id: number | null;
	kind: string;
	workflow_id: number | null;
	status: string;
	payload: Record<string, unknown>;
	output_paths: string[];
	error: string | null;
	created_at: string;
	started_at: string | null;
	completed_at: string | null;
	retry_count: number;
	/** Live snapshot while an upscale job runs (percent 0-100 + message). */
	progress?: { percent?: number; message?: string; frames?: number; total_frames?: number } | null;
}

export interface SceneVideoSettings {
	input_values?: Record<string, string | number | boolean>;
	form_workflow_id?: number;
	prompt_draft?: string;
	prompt_draft_meta?: { based_on?: string; saved_at?: string };
	/** H3 motion-context chains: user-owned "Start a new chain here". */
	chain_start?: boolean;
	/** Worker-owned chain facts for the clip's current render (read-only here). */
	latent_path?: string | null;
	latent_job_id?: number | null;
	continued_from_clip_id?: number | null;
	continued_from_job_id?: number | null;
	[key: string]: unknown;
}

export interface Scene {
	id: number;
	project_id: number;
	order_index: number;
	heading: string | null;
	action: string | null;
	dialog: string | null;
	duration_sec: number | null;
	workflow_id: number | null;
	env_image_path: string | null;
	location_id: number | null;
	video_path: string | null;
	video_settings?: SceneVideoSettings | null;
	character_ids: number[];
	item_ids?: number[];
	items?: Array<{
		id: number;
		name: string;
		description: string | null;
		reference_image_path: string | null;
		consistency_prompt: string | null;
	}>;
	characters: Array<{
		id: number;
		name: string;
		role: string | null;
		portrait_path: string | null;
		sheet_path: string | null;
	}>;
	clips: Clip[];
}

/** Shot unit: one scene expands into 1+ clips; each renders one ~5-10s video. */
export interface Clip {
	id: number;
	scene_id: number;
	project_id: number;
	order_index: number;
	description: string | null;
	shot_size: string | null;
	dialog_lines_covered: number[] | null;
	duration_sec: number | null;
	workflow_id: number | null;
	clip_path: string | null;
	video_settings?: SceneVideoSettings | null;
	/** '#3.2' — scene 3, clip 2 (display label). */
	label?: string;
}
