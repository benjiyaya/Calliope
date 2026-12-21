/**
 * Director Desk store — the stage document plus selection, view mode, undo/redo
 * (24 entries), debounced autosave with optimistic concurrency (409 → reload),
 * SSE-driven remote updates, motion keyframes and capture bookkeeping.
 *
 * The document is a `StageDocument` (see `./types`); the server's
 * `shot_composition.scene_json` is the source of truth and the camelCase wire
 * format round-trips with no translation.
 */
import { language, t } from '$lib/i18n.svelte';
import { toast } from '$lib/toast';
import {
	applyFormationActors,
	buildSceneFromPrompt,
	focalLengthToFov,
	fovToFocalLength,
	PROP_CATALOG,
	type DirectorFormationId,
} from './sceneBuilder';
import { ACTOR_SWATCH_COLORS, createStageActor } from './stageActors';
import { stageApi, type StageCapture, type StageComposition } from './api';
import {
	MAX_STAGE_DURATION_SEC,
	type Stage3DActor,
	type Stage3DCameraPin,
	type Stage3DProp,
	type Stage3DPropKind,
	type StageDocument,
	type StageKeyframe,
	type StageMotion,
	type Stage3DPoseJoints,
} from './types';

export type StageSelection = { kind: 'actor' | 'prop' | 'camera'; id: string } | null;
export type StageViewMode = 'director' | 'camera';
export type StageTransformMode = 'translate' | 'rotate' | 'scale';

const HISTORY_LIMIT = 24;
const SAVE_DEBOUNCE_MS = 500;
const KEYFRAME_EPSILON = 1 / 24;
const MAX_LOCAL_SNAPSHOTS = 24;

function uid(prefix: string): string {
	const raw =
		typeof crypto !== 'undefined' && 'randomUUID' in crypto
			? crypto.randomUUID().slice(0, 8)
			: Math.random().toString(36).slice(2, 10);
	return `${prefix}-${raw}`;
}

export function cloneDoc<T>(value: T): T {
	return JSON.parse(JSON.stringify(value)) as T;
}

function safeJson(raw: string | null | undefined): Record<string, unknown> | null {
	if (!raw) return null;
	try {
		const parsed = JSON.parse(raw);
		return parsed && typeof parsed === 'object' ? (parsed as Record<string, unknown>) : null;
	} catch {
		return null;
	}
}

function clamp(value: number, low: number, high: number): number {
	return Math.min(high, Math.max(low, value));
}

function round3(value: number): number {
	return Math.round(value * 1000) / 1000;
}

function defaultCameras(): Stage3DCameraPin[] {
	return [
		{
			id: 'cam-1',
			label: 'Cam 1 Wide',
			position: [3.8, 2.4, 4.2],
			target: [0, 1.0, 0],
			fov: 45,
			focalLengthMm: 29,
			aspectRatio: '16:9',
			shotPreset: 'ws',
		},
		{
			id: 'cam-2',
			label: 'Cam 2 OTS',
			position: [-1.8, 1.65, 2.2],
			target: [0.6, 1.25, -0.3],
			fov: 40,
			focalLengthMm: 33,
			aspectRatio: '16:9',
			shotPreset: 'ms',
		},
		{
			id: 'cam-3',
			label: 'Cam 3 Low',
			position: [1.6, 0.55, 2.6],
			target: [0, 1.55, 0],
			fov: 42,
			focalLengthMm: 31,
			aspectRatio: '16:9',
			shotPreset: 'ms',
		},
		{
			id: 'cam-4',
			label: 'Cam 4 Top',
			position: [0.2, 5.2, 1.8],
			target: [0, 0.5, 0],
			fov: 48,
			focalLengthMm: 27,
			aspectRatio: '16:9',
			shotPreset: 'ws',
		},
	];
}

function defaultActors(): Stage3DActor[] {
	return [
		{
			id: 'actor-a',
			label: 'Actor A',
			color: ACTOR_SWATCH_COLORS[0],
			position: [-0.8, 0, 0.3],
			rotationY: 0.4,
			rotation: [0, 0.4, 0],
			height: 1.72,
			posePreset: 'dialogue',
		},
		{
			id: 'actor-b',
			label: 'Actor B',
			color: ACTOR_SWATCH_COLORS[1],
			position: [0.8, 0, -0.3],
			rotationY: -2.6,
			rotation: [0, -2.6, 0],
			height: 1.7,
			posePreset: 'dialogue',
		},
	];
}

export function blankStageDoc(): StageDocument {
	return {
		version: 2,
		cameras: defaultCameras(),
		actors: defaultActors(),
		props: [],
		lightingPreset: 'studio',
		presetId: 'interior-stage-room',
		showGrid: true,
		showThirds: true,
		activeCameraId: 'cam-1',
		startCameraId: 'cam-1',
		endCameraId: 'cam-2',
		scenePrompt: '',
		keyLightAngle: 42,
		ambientIntensity: 1,
		snapshots: [],
		motion: { durationSec: 8, actorTracks: {}, cameraTrack: [] },
		gates: {},
	};
}

function normalizeDoc(raw: StageDocument | undefined | null): StageDocument {
	const base = raw && typeof raw === 'object' ? raw : {};
	const doc: StageDocument = { ...blankStageDoc(), ...base, version: 2 };
	if (!Array.isArray(doc.cameras) || doc.cameras.length === 0) doc.cameras = defaultCameras();
	if (!Array.isArray(doc.actors) || doc.actors.length === 0) doc.actors = defaultActors();
	if (!Array.isArray(doc.props)) doc.props = [];
	if (!Array.isArray(doc.snapshots)) doc.snapshots = [];
	const motion = doc.motion;
	doc.motion = {
		durationSec: clamp(Number(motion?.durationSec) || 8, 1, MAX_STAGE_DURATION_SEC),
		actorTracks: motion?.actorTracks ?? {},
		cameraTrack: motion?.cameraTrack ?? [],
	};
	if (!doc.lightingPreset) doc.lightingPreset = 'studio';
	if (typeof doc.keyLightAngle !== 'number') doc.keyLightAngle = 42;
	if (typeof doc.ambientIntensity !== 'number') doc.ambientIntensity = 1;
	if (!doc.activeCameraId || !doc.cameras.some((c) => c.id === doc.activeCameraId)) {
		doc.activeCameraId = doc.cameras[0].id;
	}
	if (!doc.startCameraId || !doc.cameras.some((c) => c.id === doc.startCameraId)) {
		doc.startCameraId = doc.cameras[0].id;
	}
	if (!doc.endCameraId || !doc.cameras.some((c) => c.id === doc.endCameraId)) {
		doc.endCameraId = doc.cameras[1]?.id ?? doc.cameras[0].id;
	}
	if (!doc.gates || typeof doc.gates !== 'object') doc.gates = {};
	return doc;
}

export function cameraFov(camera: Stage3DCameraPin | undefined, fallback = 45): number {
	if (!camera) return fallback;
	if (camera.focalLengthMm !== undefined) return focalLengthToFov(camera.focalLengthMm);
	return camera.fov ?? fallback;
}

export function cameraFocal(camera: Stage3DCameraPin | undefined): number {
	if (!camera) return 35;
	if (camera.focalLengthMm !== undefined) return camera.focalLengthMm;
	return fovToFocalLength(camera.fov ?? 45);
}

function nextCameraNumber(cameras: Stage3DCameraPin[]): number {
	let highest = 0;
	for (const cam of cameras) {
		const m = /^cam-(\d+)$/.exec(cam.id);
		if (m) highest = Math.max(highest, Number(m[1]));
	}
	return highest + 1;
}

export class StageStore {
	compositionId = $state<number | null>(null);
	title = $state('Untitled stage');
	canvasId = $state<number | null>(null);
	projectId = $state<number | null>(null);
	updatedAt = $state<string | null>(null);
	doc = $state<StageDocument>(blankStageDoc());
	loaded = $state(false);
	selected = $state<StageSelection>(null);
	viewMode = $state<StageViewMode>('director');
	transformMode = $state<StageTransformMode>('translate');
	dragInProgress = $state(false);
	saving = $state(false);
	lastSavedAt = $state<number | null>(null);
	history = $state<StageDocument[]>([]);
	future = $state<StageDocument[]>([]);
	captures = $state<StageCapture[]>([]);
	captureBusy = $state(false);
	syncing = $state(false);
	recording = $state(false);
	playhead = $state(0);
	playing = $state(false);

	private saveTimer: ReturnType<typeof setTimeout> | null = null;
	private gestureSnapshot: StageDocument | null = null;
	private pendingRemote = false;
	private lastCaptureRequestSig = '';

	// ── derived helpers ────────────────────────────────────────────

	get activeCamera(): Stage3DCameraPin {
		return this.doc.cameras.find((c) => c.id === this.doc.activeCameraId) ?? this.doc.cameras[0];
	}

	get startCamera(): Stage3DCameraPin {
		return this.doc.cameras.find((c) => c.id === this.doc.startCameraId) ?? this.doc.cameras[0];
	}

	get endCamera(): Stage3DCameraPin {
		return (
			this.doc.cameras.find((c) => c.id === this.doc.endCameraId) ??
			this.doc.cameras[1] ??
			this.doc.cameras[0]
		);
	}

	get selectedActor(): Stage3DActor | undefined {
		return this.selected?.kind === 'actor'
			? this.doc.actors.find((a) => a.id === this.selected?.id)
			: undefined;
	}

	get selectedProp(): Stage3DProp | undefined {
		return this.selected?.kind === 'prop'
			? (this.doc.props ?? []).find((p) => p.id === this.selected?.id)
			: undefined;
	}

	get selectedCamera(): Stage3DCameraPin | undefined {
		return this.selected?.kind === 'camera'
			? this.doc.cameras.find((c) => c.id === this.selected?.id)
			: undefined;
	}

	get motion(): StageMotion {
		return this.doc.motion ?? { durationSec: 8, actorTracks: {}, cameraTrack: [] };
	}

	get canUndo(): boolean {
		return this.history.length > 0;
	}

	get canRedo(): boolean {
		return this.future.length > 0;
	}

	// ── server sync ────────────────────────────────────────────────

	async loadBySession(sessionId: number): Promise<StageComposition> {
		const comp = await stageApi.getBySession(sessionId);
		this.applyServer(comp);
		return comp;
	}

	async loadById(compositionId: number): Promise<StageComposition> {
		const comp = await stageApi.getComposition(compositionId);
		this.applyServer(comp);
		return comp;
	}

	async loadByCanvas(canvasId: number): Promise<StageComposition> {
		const comp = await stageApi.getByCanvas(canvasId);
		this.applyServer(comp);
		return comp;
	}

	applyServer(comp: StageComposition): void {
		if (this.saveTimer) {
			clearTimeout(this.saveTimer);
			this.saveTimer = null;
		}
		this.compositionId = comp.id;
		this.title = comp.title;
		this.canvasId = comp.canvas_id ?? null;
		this.projectId = comp.project_id ?? null;
		this.updatedAt = comp.updated_at ?? null;
		this.doc = normalizeDoc(comp.scene);
		const prevSelected = this.selected;
		const stillThere =
			prevSelected &&
			((prevSelected.kind === 'actor' && this.doc.actors.some((a) => a.id === prevSelected.id)) ||
				(prevSelected.kind === 'prop' && (this.doc.props ?? []).some((p) => p.id === prevSelected.id)) ||
				(prevSelected.kind === 'camera' && this.doc.cameras.some((c) => c.id === prevSelected.id)));
		if (!stillThere) {
			this.selected = this.doc.actors[0] ? { kind: 'actor', id: this.doc.actors[0].id } : null;
		}
		this.history = [];
		this.future = [];
		this.playhead = Math.min(this.playhead, this.motion.durationSec);
		this.playing = false;
		this.loaded = true;
	}

	async reload(): Promise<void> {
		if (this.compositionId == null) return;
		try {
			const fresh = await stageApi.getComposition(this.compositionId);
			this.applyServer(fresh);
		} catch {
			/* keep current doc */
		}
	}

	scheduleSave(): void {
		if (this.compositionId == null) return;
		if (this.saveTimer) clearTimeout(this.saveTimer);
		this.saveTimer = setTimeout(() => {
			this.saveTimer = null;
			void this.flushSave();
		}, SAVE_DEBOUNCE_MS);
	}

	async flushSave(): Promise<void> {
		if (this.saveTimer) {
			clearTimeout(this.saveTimer);
			this.saveTimer = null;
		}
		if (this.compositionId == null) return;
		const id = this.compositionId;
		this.saving = true;
		const res = await stageApi.patchComposition(id, {
			scene_json: JSON.stringify(this.doc),
			...(this.updatedAt ? { base_updated_at: this.updatedAt } : {}),
		});
		this.saving = false;
		if (res.ok) {
			if (this.compositionId === id) {
				this.updatedAt = res.composition.updated_at ?? this.updatedAt;
				this.lastSavedAt = Date.now();
			}
			return;
		}
		if (res.conflict) {
			// Another tab or the agent wrote in between — reload the authoritative doc.
			try {
				const fresh = await stageApi.getComposition(id);
				if (this.compositionId === id) {
					this.applyServer(fresh);
					toast.info(t('stage.serverReloaded'));
				}
			} catch {
				/* ignore */
			}
			return;
		}
		if (res.status !== 0) toast.error(res.message);
	}

	/** SSE `shot.updated`: apply remote (agent / other tab) edits unless dragging. */
	async handleShotUpdated(data: { shot_id?: number; reason?: string }): Promise<void> {
		if (data.shot_id !== this.compositionId || this.compositionId == null) return;
		const reason = data.reason ?? '';
		// Our own PATCH echoes reason=patched (create_capture does not publish it).
		if (reason === 'patched' || reason === 'created') return;
		if (this.dragInProgress) {
			this.pendingRemote = true;
			return;
		}
		await this.reload();
	}

	// ── history + commits ──────────────────────────────────────────

	commit(next: StageDocument, recordUndo = true): void {
		if (recordUndo) {
			this.history = [...this.history, cloneDoc(this.doc)].slice(-HISTORY_LIMIT);
			this.future = [];
		}
		this.doc = next;
		this.ensureSelection();
		this.scheduleSave();
	}

	patchStage(patch: Partial<StageDocument>, recordUndo = true): void {
		this.commit({ ...this.doc, ...patch }, recordUndo);
	}

	ensureSelection(): void {
		const sel = this.selected;
		if (!sel) return;
		const alive =
			(sel.kind === 'actor' && this.doc.actors.some((a) => a.id === sel.id)) ||
			(sel.kind === 'prop' && (this.doc.props ?? []).some((p) => p.id === sel.id)) ||
			(sel.kind === 'camera' && this.doc.cameras.some((c) => c.id === sel.id));
		if (!alive) {
			this.selected = this.doc.actors[0] ? { kind: 'actor', id: this.doc.actors[0].id } : null;
		}
	}

	select(selection: StageSelection): void {
		this.selected = selection;
	}

	beginGesture(): void {
		this.gestureSnapshot = cloneDoc(this.doc);
		this.dragInProgress = true;
	}

	endGesture(): void {
		this.dragInProgress = false;
		const snap = this.gestureSnapshot;
		this.gestureSnapshot = null;
		if (snap && JSON.stringify(snap) !== JSON.stringify(this.doc)) {
			this.history = [...this.history, snap].slice(-HISTORY_LIMIT);
			this.future = [];
		}
		if (this.pendingRemote) {
			this.pendingRemote = false;
			void this.handleShotUpdated({ shot_id: this.compositionId ?? undefined, reason: 'remote' });
		} else {
			this.scheduleSave();
		}
	}

	/** Live transform from the gizmo during a drag — no history (the gesture owns it). */
	liveActorTransform(actorId: string, patch: Partial<Stage3DActor>): void {
		const actor = this.doc.actors.find((a) => a.id === actorId);
		if (!actor) return;
		if (patch.position) actor.position = [...patch.position] as [number, number, number];
		if (patch.rotation) actor.rotation = [...patch.rotation] as [number, number, number];
		if (patch.rotationY !== undefined) actor.rotationY = patch.rotationY;
		if (patch.scale) actor.scale = [...patch.scale] as [number, number, number];
		this.scheduleSave();
	}

	livePropTransform(propId: string, patch: Partial<Stage3DProp>): void {
		const prop = (this.doc.props ?? []).find((p) => p.id === propId);
		if (!prop) return;
		if (patch.position) prop.position = [...patch.position] as [number, number, number];
		if (patch.rotation) prop.rotation = [...patch.rotation] as [number, number, number];
		if (patch.scale) prop.scale = [...patch.scale] as [number, number, number];
		this.scheduleSave();
	}

	liveCameraPose(
		cameraId: string,
		pose: { position?: [number, number, number]; target?: [number, number, number] },
	): void {
		const cam = this.doc.cameras.find((c) => c.id === cameraId);
		if (!cam) return;
		if (pose.position) cam.position = [...pose.position] as [number, number, number];
		if (pose.target) cam.target = [...pose.target] as [number, number, number];
		this.scheduleSave();
	}

	undo(): void {
		if (this.history.length === 0) return;
		const prev = this.history[this.history.length - 1];
		this.history = this.history.slice(0, -1);
		this.future = [...this.future, cloneDoc(this.doc)];
		this.doc = cloneDoc(prev);
		this.ensureSelection();
		this.scheduleSave();
	}

	redo(): void {
		if (this.future.length === 0) return;
		const next = this.future[this.future.length - 1];
		this.future = this.future.slice(0, -1);
		this.history = [...this.history, cloneDoc(this.doc)].slice(-HISTORY_LIMIT);
		this.doc = cloneDoc(next);
		this.ensureSelection();
		this.scheduleSave();
	}

	// ── actors ─────────────────────────────────────────────────────

	addActor(): void {
		const actor = createStageActor(this.doc.actors, t('stage.actor'), 0);
		if (!actor) {
			toast.info(t('stage.actorLimit'));
			return;
		}
		this.commit({ ...this.doc, actors: [...this.doc.actors, actor] });
		this.selected = { kind: 'actor', id: actor.id };
	}

	updateActor(actorId: string, patch: Partial<Stage3DActor>, recordUndo = true): void {
		const actors = this.doc.actors.map((a) => {
			if (a.id !== actorId) return a;
			const next = { ...a, ...patch };
			if (patch.rotationY !== undefined && patch.rotation === undefined) {
				next.rotation = [0, patch.rotationY, 0];
			}
			return next;
		});
		this.commit({ ...this.doc, actors }, recordUndo);
	}

	setActorJoints(actorId: string, joints: Stage3DPoseJoints): void {
		const actors = this.doc.actors.map((a) =>
			a.id === actorId
				? { ...a, ...(Object.keys(joints).length ? { poseJoints: { ...joints } } : {}) }
				: a,
		);
		if (!Object.keys(joints).length) {
			for (const a of actors) {
				if (a.id === actorId) delete a.poseJoints;
			}
		}
		this.commit({ ...this.doc, actors });
	}

	removeActor(actorId: string): void {
		if (this.doc.actors.length <= 1) {
			toast.info(t('stage.lastActor'));
			return;
		}
		const actors = this.doc.actors.filter((a) => a.id !== actorId);
		const tracks = { ...this.motion.actorTracks };
		delete tracks[actorId];
		this.commit({ ...this.doc, actors, motion: { ...this.motion, actorTracks: tracks } });
	}

	applyFormation(formation: DirectorFormationId): void {
		this.commit({ ...this.doc, actors: applyFormationActors(this.doc.actors, formation) });
	}

	// ── props ──────────────────────────────────────────────────────

	addProp(kind: Exclude<Stage3DPropKind, 'glb'>): void {
		const props = this.doc.props ?? [];
		const item = PROP_CATALOG.find((p) => p.kind === kind) ?? PROP_CATALOG[0];
		const index = props.length;
		const position: [number, number, number] = [
			round3(((index % 4) - 1.5) * 1.1),
			0,
			round3(Math.floor(index / 4) * 1.2 - 0.4),
		];
		const prop: Stage3DProp = {
			id: uid('prop'),
			label: `${language.current === 'zh' ? item.labelZh : item.labelEn} ${index + 1}`,
			kind,
			position,
			rotation: [0, 0, 0],
			scale: [...item.defaultScale] as [number, number, number],
			color: item.defaultColor,
		};
		this.commit({ ...this.doc, props: [...props, prop] });
		this.selected = { kind: 'prop', id: prop.id };
	}

	updateProp(propId: string, patch: Partial<Stage3DProp>): void {
		const props = (this.doc.props ?? []).map((p) => (p.id === propId ? { ...p, ...patch } : p));
		this.commit({ ...this.doc, props });
	}

	duplicateProp(prop: Stage3DProp): void {
		const props = this.doc.props ?? [];
		if (props.length >= 64) {
			toast.info(t('stage.propLimit'));
			return;
		}
		const copy: Stage3DProp = {
			...cloneDoc(prop),
			id: uid('prop'),
			label: `${prop.label} ${t('stage.copySuffix')}`,
			position: [round3(prop.position[0] + 0.6), prop.position[1], round3(prop.position[2] + 0.4)],
		};
		this.commit({ ...this.doc, props: [...props, copy] });
		this.selected = { kind: 'prop', id: copy.id };
	}

	removeProp(propId: string): void {
		this.commit({ ...this.doc, props: (this.doc.props ?? []).filter((p) => p.id !== propId) });
	}

	// ── cameras ────────────────────────────────────────────────────

	addCameraFromView(pose: { position: [number, number, number]; target: [number, number, number]; fov: number }): void {
		if (this.doc.cameras.length >= 24) {
			toast.info(t('stage.cameraLimit'));
			return;
		}
		const number = nextCameraNumber(this.doc.cameras);
		const mm = fovToFocalLength(clamp(pose.fov, 12, 110));
		const cam: Stage3DCameraPin = {
			id: `cam-${number}`,
			label: language.current === 'zh' ? `机位 ${number}` : `Cam ${number}`,
			position: pose.position.map(round3) as [number, number, number],
			target: pose.target.map(round3) as [number, number, number],
			fov: focalLengthToFov(mm),
			focalLengthMm: mm,
			aspectRatio: this.activeCamera?.aspectRatio ?? '16:9',
		};
		this.commit({ ...this.doc, cameras: [...this.doc.cameras, cam], activeCameraId: cam.id });
		this.selected = { kind: 'camera', id: cam.id };
	}

	updateCamera(cameraId: string, patch: Partial<Stage3DCameraPin>, recordUndo = true): void {
		const cameras = this.doc.cameras.map((cam) => {
			if (cam.id !== cameraId) return cam;
			const next = { ...cam, ...patch };
			if (patch.focalLengthMm !== undefined && patch.fov === undefined) {
				next.fov = focalLengthToFov(patch.focalLengthMm);
			}
			if (patch.fov !== undefined && patch.focalLengthMm === undefined) {
				next.focalLengthMm = fovToFocalLength(patch.fov);
			}
			return next;
		});
		this.commit({ ...this.doc, cameras }, recordUndo);
	}

	overwriteCameraWithView(
		cameraId: string,
		pose: { position: [number, number, number]; target: [number, number, number]; fov: number },
	): void {
		const mm = fovToFocalLength(clamp(pose.fov, 12, 110));
		this.updateCamera(cameraId, {
			position: pose.position.map(round3) as [number, number, number],
			target: pose.target.map(round3) as [number, number, number],
			fov: focalLengthToFov(mm),
			focalLengthMm: mm,
		});
	}

	removeCamera(cameraId: string): void {
		if (this.doc.cameras.length <= 1) {
			toast.info(t('stage.lastCamera'));
			return;
		}
		const cameras = this.doc.cameras.filter((c) => c.id !== cameraId);
		const fallback = cameras[0].id;
		const pick = (id: string | undefined) => (!id || id === cameraId ? fallback : id);
		this.commit({
			...this.doc,
			cameras,
			activeCameraId: pick(this.doc.activeCameraId),
			startCameraId: pick(this.doc.startCameraId),
			endCameraId: pick(this.doc.endCameraId),
			snapshots: this.doc.snapshots,
		});
	}

	setActiveCamera(cameraId: string): void {
		if (!this.doc.cameras.some((c) => c.id === cameraId)) return;
		this.patchStage({ activeCameraId: cameraId }, false);
	}

	setCameraMove(startCameraId?: string, endCameraId?: string): void {
		const patch: Partial<StageDocument> = {};
		if (startCameraId && this.doc.cameras.some((c) => c.id === startCameraId)) {
			patch.startCameraId = startCameraId;
		}
		if (endCameraId && this.doc.cameras.some((c) => c.id === endCameraId)) {
			patch.endCameraId = endCameraId;
		}
		if (Object.keys(patch).length) this.patchStage(patch);
	}

	// ── lighting / environment / prompt ────────────────────────────

	setLighting(patch: {
		lightingPreset?: StageDocument['lightingPreset'];
		keyLightAngle?: number;
		ambientIntensity?: number;
	}): void {
		this.patchStage(patch);
	}

	setEnvironment(patch: { scenePrompt?: string; glbPath?: string | null; backdropImagePath?: string | null }): void {
		const next: Partial<StageDocument> = {};
		if (patch.scenePrompt !== undefined) next.scenePrompt = patch.scenePrompt;
		if (patch.glbPath !== undefined) {
			if (patch.glbPath) next.glbPath = patch.glbPath;
		}
		if (patch.backdropImagePath !== undefined) {
			if (patch.backdropImagePath) next.backdropImagePath = patch.backdropImagePath;
		}
		const doc = { ...this.doc, ...next };
		if (patch.glbPath === null) delete doc.glbPath;
		if (patch.backdropImagePath === null) delete doc.backdropImagePath;
		this.commit(doc);
	}

	setShowGrid(visible: boolean): void {
		this.patchStage({ showGrid: visible }, false);
	}

	setShowThirds(visible: boolean): void {
		this.patchStage({ showThirds: visible }, false);
	}

	buildFromPrompt(prompt: string): void {
		const text = prompt.trim();
		if (!text) return;
		const built = buildSceneFromPrompt(text.slice(0, 4000), language.current === 'zh');
		const lower = text.toLowerCase();
		let active = 'cam-1';
		if (/top-?down|俯拍|上帝视角|bird/i.test(lower)) active = 'cam-3';
		else if (/low-?angle|低仰|仰拍|低机位/i.test(lower)) active = 'cam-3';
		else if (/close-?up|特写|近景/i.test(lower)) active = 'cam-4';
		const motion = this.motion;
		this.commit({
			...this.doc,
			actors: built.actors,
			props: built.props,
			cameras: built.cameras,
			lightingPreset: built.lightingPreset,
			activeCameraId: active,
			startCameraId: 'cam-1',
			endCameraId: 'cam-2',
			scenePrompt: text.slice(0, 4000),
			motion: { ...motion, actorTracks: {} },
		});
		this.selected = built.actors[0] ? { kind: 'actor', id: built.actors[0].id } : null;
	}

	// ── motion ─────────────────────────────────────────────────────

	private setMotion(next: StageMotion): void {
		const durationSec = clamp(next.durationSec, 1, MAX_STAGE_DURATION_SEC);
		this.commit({ ...this.doc, motion: { ...next, durationSec } });
		if (this.playhead > durationSec) this.playhead = durationSec;
	}

	addKeyframe(actorId: string, time: number, override?: Partial<StageKeyframe>): void {
		const actor = this.doc.actors.find((a) => a.id === actorId);
		if (!actor) return;
		const t0 = clamp(Number(time) || 0, 0, MAX_STAGE_DURATION_SEC);
		const motion = this.motion;
		const track = [...(motion.actorTracks[actorId] ?? [])];
		const entry: StageKeyframe = {
			id: uid('kf'),
			time: round3(t0),
			position: override?.position ? [...override.position] : [...actor.position],
			rotationY: override?.rotationY ?? actor.rotationY ?? 0,
			...(actor.uniformScale !== undefined ? { uniformScale: actor.uniformScale } : {}),
			...(actor.poseJoints && Object.keys(actor.poseJoints).length
				? { joints: { ...actor.poseJoints } }
				: {}),
			...override,
		};
		const idx = track.findIndex((k) => Math.abs(k.time - t0) <= KEYFRAME_EPSILON);
		if (idx >= 0) {
			entry.id = track[idx].id;
			track[idx] = entry;
		} else {
			track.push(entry);
		}
		track.sort((a, b) => a.time - b.time);
		const actorTracks = { ...motion.actorTracks, [actorId]: track };
		this.setMotion({
			...motion,
			actorTracks,
			durationSec: Math.max(motion.durationSec, t0),
		});
	}

	updateKeyframe(actorId: string, keyframeId: string, patch: Partial<StageKeyframe>): void {
		const motion = this.motion;
		const track = motion.actorTracks[actorId];
		if (!track) return;
		const next = track
			.map((k) => {
				if (k.id !== keyframeId) return k;
				const merged = { ...k, ...patch };
				if (patch.time !== undefined) merged.time = round3(clamp(patch.time, 0, MAX_STAGE_DURATION_SEC));
				return merged;
			})
			.sort((a, b) => a.time - b.time);
		const latest = next.reduce((max, k) => Math.max(max, k.time), 0);
		this.setMotion({
			...motion,
			actorTracks: { ...motion.actorTracks, [actorId]: next },
			durationSec: Math.max(motion.durationSec, latest),
		});
	}

	moveKeyframeTime(actorId: string, keyframeId: string, time: number): void {
		this.updateKeyframe(actorId, keyframeId, { time });
	}

	removeKeyframe(actorId: string, keyframeId: string): void {
		const motion = this.motion;
		const track = motion.actorTracks[actorId] ?? [];
		if (track.length <= 1) {
			toast.info(t('stage.lastKeyframe'));
			return;
		}
		const next = track.filter((k) => k.id !== keyframeId);
		const actorTracks = { ...motion.actorTracks };
		if (next.length) actorTracks[actorId] = next;
		else delete actorTracks[actorId];
		this.setMotion({ ...motion, actorTracks });
	}

	setDuration(seconds: number): void {
		const duration = clamp(Number(seconds) || 8, 1, MAX_STAGE_DURATION_SEC);
		this.setMotion({ ...this.motion, durationSec: duration });
	}

	clearMotion(): void {
		this.setMotion({ ...this.motion, actorTracks: {}, cameraTrack: [] });
	}

	setPlayhead(time: number): void {
		this.playhead = clamp(time, 0, this.motion.durationSec);
	}

	setPlaying(playing: boolean): void {
		this.playing = playing;
	}

	// ── captures ───────────────────────────────────────────────────

	async refreshCaptures(): Promise<void> {
		if (this.compositionId == null) return;
		this.captures = await stageApi.listCaptures(this.compositionId);
	}

	/** Stamp the camera pin + snapshot locally, mirroring the server route. */
	stampCaptureLocally(cameraId: string | undefined, filePath: string | null, label: string, kind: string): void {
		if (!filePath) return;
		const doc = this.doc;
		const cameras = doc.cameras.map((c) =>
			cameraId && c.id === cameraId && kind === 'image'
				? {
						...c,
						lastCapturePath: filePath,
						lastCaptureUrl: `/api/file?path=${encodeURIComponent(filePath)}`,
					}
				: c,
		);
		const snap = {
			id: uid('snap'),
			cameraId: cameraId ?? '',
			label: label || t('stage.capture'),
			assetPath: filePath,
			createdAt: new Date().toISOString(),
		};
		const snapshots = [snap, ...(doc.snapshots ?? [])].slice(0, MAX_LOCAL_SNAPSHOTS);
		this.doc = { ...doc, cameras, snapshots };
	}

	async addCaptureFromDataUrl(
		dataUrl: string,
		label: string,
		opts: { cameraId?: string; meta?: Record<string, unknown> } = {},
	): Promise<StageCapture | null> {
		if (this.compositionId == null) return null;
		const saved = await stageApi.uploadCapture(this.compositionId, dataUrl, label, opts);
		if (!saved) return null;
		await this.refreshCaptures();
		this.stampCaptureLocally(opts.cameraId, saved.file_path, label, saved.kind);
		// The capture route bumps the composition's updated_at — keep the token fresh.
		if (saved.composition_updated_at) this.updatedAt = saved.composition_updated_at;
		return saved;
	}

	async deleteCapture(captureId: number): Promise<void> {
		if (this.compositionId == null) return;
		await stageApi.deleteCapture(this.compositionId, captureId);
		await this.refreshCaptures();
	}

	/** Poll the composition for a pending agent / UI capture request (deduped). */
	async pollCaptureRequest(): Promise<Record<string, unknown> | null> {
		if (this.compositionId == null) return null;
		try {
			const resp = await fetch(`/api/shots/${this.compositionId}`);
			if (!resp.ok) return null;
			const comp = (await resp.json()) as StageComposition;
			// Do NOT adopt comp.updated_at here: a pending local edit may be
			// saving against the previous token (a 409 must still fire).
			if (!comp.capture_request_json) {
				this.lastCaptureRequestSig = '';
				return null;
			}
			const req = safeJson(comp.capture_request_json);
			if (!req) return null;
			const sig = JSON.stringify(req);
			if (sig === this.lastCaptureRequestSig) return null;
			this.lastCaptureRequestSig = sig;
			return req;
		} catch {
			return null;
		}
	}

	async recordGate(gate: 'brief' | 'cut', note?: string): Promise<void> {
		if (this.compositionId == null) return;
		const res = await stageApi.recordGate(this.compositionId, gate, { note });
		const gates = { ...(this.doc.gates ?? {}), ...res.gates };
		this.doc = { ...this.doc, gates };
		try {
			const fresh = await stageApi.getComposition(this.compositionId);
			this.updatedAt = fresh.updated_at ?? this.updatedAt;
		} catch {
			/* ignore */
		}
	}

	// ── uploads (model / backdrop) ─────────────────────────────────

	async uploadFileToAssets(file: File): Promise<string | null> {
		const form = new FormData();
		form.append('file', file);
		try {
			const resp = await fetch('/api/playground/uploads', { method: 'POST', body: form });
			if (!resp.ok) {
				let detail = `${resp.status}`;
				try {
					const body = (await resp.json()) as { detail?: string };
					if (body?.detail) detail = body.detail;
				} catch {
					/* ignore */
				}
				throw new Error(detail);
			}
			const body = (await resp.json()) as { path?: string };
			return body.path ?? null;
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('stage.uploadFailed'));
			return null;
		}
	}
}

export function createStageStore(): StageStore {
	return new StageStore();
}

export const stageStore = createStageStore();
