<script lang="ts">
	/**
	 * Canvas flow workspace — the Svelte Flow stage plus the refreshed chrome
	 * (ported conventions from nexu-io/opentv's CanvasWorkspace):
	 * CanvasTopBar, CanvasToolRail + CanvasDrawers, NodeFrame-based cards,
	 * NodeParamDock for the single selection, MultiSelectBar, context menu,
	 * QuickConnectMenu (drop a wire on empty canvas), CanvasBottomBar, semantic
	 * edges with a flowing connection line, keyboard shortcuts.
	 *
	 * The page keeps session/chat wiring and queries; this component owns the
	 * graph projection/sync (drag-defer + viewport persistence in graph.svelte.ts),
	 * node/edge mutations and selection.
	 */
	import { untrack } from 'svelte';
	import { toStore } from 'svelte/store';
	import { createQuery, useQueryClient } from '@tanstack/svelte-query';
	import { goto } from '$app/navigation';
	import {
		SvelteFlow,
		MiniMap,
		Background,
		BackgroundVariant,
		Panel,
		type Connection,
		type Edge,
		type Node,
		type Viewport,
	} from '@xyflow/svelte';
	import '@xyflow/svelte/dist/style.css';
	import '$lib/canvas/tokens.css';
	import ImageLightbox from '$lib/components/ImageLightbox.svelte';
	import { t } from '$lib/i18n.svelte';
	import { storageSet } from '$lib/storage';
	import { toast } from '$lib/toast';
	import {
		assetUrl,
		canvasApi,
		projects,
		type CanvasGraph,
		type Job,
	} from '$lib/api';
	import type { WorkflowOption } from '$lib/agentComposer';
	import { clipPresentation, currentClipPaths, outputEdges, storyEdges } from '$lib/canvas/storyEdges';
	import EntityNode from '$lib/canvas/EntityNode.svelte';
	import ArtifactNodeComp from '$lib/canvas/ArtifactNode.svelte';
	import WorkflowNode from '$lib/canvas/WorkflowNode.svelte';
	import StageNode from '$lib/canvas/StageNode.svelte';
	import SemanticEdge from '$lib/canvas/SemanticEdge.svelte';
	import FlowingConnectionLine from '$lib/canvas/FlowingConnectionLine.svelte';
	import FlowBridge, { type FlowApi } from '$lib/canvas/FlowBridge.svelte';
	import CanvasTopBar from '$lib/canvas/CanvasTopBar.svelte';
	import CanvasToolRail, { type DrawerId } from '$lib/canvas/CanvasToolRail.svelte';
	import CanvasDrawers, { type DrawerAsset, type DrawerNode } from '$lib/canvas/CanvasDrawers.svelte';
	import NodeParamDock, { type DockNode } from '$lib/canvas/NodeParamDock.svelte';
	import MultiSelectBar from '$lib/canvas/MultiSelectBar.svelte';
	import CanvasBottomBar from '$lib/canvas/CanvasBottomBar.svelte';
	import CanvasContextMenu, { type ContextTarget } from '$lib/canvas/CanvasContextMenu.svelte';
	import QuickConnectMenu, { type QuickConnectState } from '$lib/canvas/QuickConnectMenu.svelte';
	import {
		EDGE_ROLES,
		flowNodeId,
		jobPrompt,
		loadStoredViewport,
		longestText,
		mediaFor,
		mediaRefs,
		saveStoredViewport,
		storedFlowEdges,
		validViewport,
	} from '$lib/canvas/graph.svelte';
	import { alignNodes, spawnPosition, type AlignMode } from '$lib/canvas/layout';
	import { stageApi, type StageCapture } from '$lib/stage/api';

	interface Props {
		canvasId: number;
		graph: CanvasGraph | null;
		graphLoading: boolean;
		jobs: Job[];
		workflows: WorkflowOption[];
		stageSignal?: number;
		/** Chat / session actions handled by the page. */
		onRename: (title: string) => Promise<void> | void;
		onUnlink: () => void;
		onLink: (projectId: number) => void;
		linkableProjects: { id: number; title: string }[];
		activeSession: { id: number; title: string; project_id: number | null } | null;
		running: boolean;
		onSendToAgent: (text: string) => void;
	}

	let {
		canvasId,
		graph,
		graphLoading,
		jobs,
		workflows,
		stageSignal = 0,
		onRename,
		onUnlink,
		onLink,
		linkableProjects,
		activeSession,
		running,
		onSendToAgent,
	}: Props = $props();

	const client = useQueryClient();

	// ---- project assets / scenes (project canvases only) --------------------

	const projectId = $derived(graph?.canvas.project_id ?? null);
	const assetsQuery = createQuery(
		toStore(() => ({
			queryKey: ['canvas-assets', projectId ?? 'none'],
			queryFn: () => projects.getAssets(projectId!),
			enabled: projectId != null,
		})),
	);
	const scenesQuery = createQuery(
		toStore(() => ({
			queryKey: ['canvas-scenes', projectId ?? 'none'],
			queryFn: () => projects.getScenes(projectId!),
			enabled: projectId != null,
		})),
	);

	// ---- flow graph state ----------------------------------------------------

	const nodeTypes = {
		entity: EntityNode,
		image: ArtifactNodeComp,
		video: ArtifactNodeComp,
		workflow: WorkflowNode,
		stage: StageNode,
	};
	const edgeTypes = { semantic: SemanticEdge };

	// $state.raw: Svelte Flow treats node arrays as immutable.
	let nodes = $state.raw<Node[]>([]);
	let edges = $state.raw<Edge[]>([]);

	let syncVersion = $state(0);
	let loadedGraphAt = $state(0);
	let dragInProgress = $state(false);
	let rebuildPending = $state(false);

	// ---- view chrome state ---------------------------------------------------

	let containerEl: HTMLElement | undefined = $state();
	let viewW = $state(1000);
	let viewH = $state(700);
	let drawer = $state<DrawerId | null>(null);
	let minimap = $state(true);
	let tidying = $state(false);
	let addBusy = $state(false);
	let busy = $state(false);

	let selectedServerIds = $state<number[]>([]);
	let dockAnchor = $state<{ x: number; y: number; w: number; h: number } | null>(null);
	let pointer = { x: 0, y: 0 };
	let flowApi: FlowApi | null = null;

	let preview = $state<{ src: string; kind: 'image' | 'video'; caption: string } | null>(null);
	let contextMenu = $state<ContextTarget | null>(null);
	let quickConnect = $state<QuickConnectState | null>(null);
	let clipboard = $state<{ nodeId: number; title: string } | null>(null);
	let stageCaptures = $state<StageCapture[]>([]);

	// Move undo/redo (Ctrl+Z / Ctrl+Y): positions of all live cards.
	let moveUndo: Record<number, { x: number; y: number }>[] = [];
	let moveRedo: Record<number, { x: number; y: number }>[] = [];
	let dragBefore: Record<number, { x: number; y: number }> | null = null;

	// ---- viewport persistence (same rules as before) ------------------------

	let viewportTimeout: ReturnType<typeof setTimeout> | undefined;
	let initialViewport = $state<Viewport | undefined>(undefined);
	let viewport = $state<Viewport>({ x: 0, y: 0, zoom: 1 });

	// svelte-ignore state_referenced_locally
	if (initialViewport === undefined) {
		let parsed: Viewport | null = null;
		// svelte-ignore state_referenced_locally
		const storedJson = graph?.canvas.viewport_json;
		if (storedJson) {
			try {
				parsed = JSON.parse(storedJson) as Viewport;
			} catch {
				parsed = null;
			}
		}
		const local = loadStoredViewport(canvasId);
		const chosen = validViewport(parsed) ? parsed : (local ?? undefined);
		// svelte-ignore state_referenced_locally
		initialViewport = chosen;
		if (chosen) viewport = chosen;
	}

	let initAsserted = false;
	function assertViewportOnInit() {
		if (initAsserted) return;
		initAsserted = true;
		if (initialViewport) viewport = initialViewport;
	}

	function scheduleViewportSave(v: Viewport) {
		viewport = v;
		clearTimeout(viewportTimeout);
		viewportTimeout = setTimeout(() => {
			const json = JSON.stringify(v);
			saveStoredViewport(canvasId, v);
			void canvasApi.patchCanvas(canvasId, { viewport_json: json }).catch(() => undefined);
		}, 500);
		queueDockAnchorRefresh();
	}

	function onViewportInput(v: Viewport) {
		viewport = v;
	}

	// ---- media helpers -------------------------------------------------------

	function openMediaPreview(kind: 'image' | 'video', path: string | null, caption: string) {
		const src = assetUrl(path);
		if (!src) return;
		preview = { src, kind, caption };
	}

	function buildMediaReferences(stored: Record<string, unknown> | null | undefined) {
		return mediaRefs(stored);
	}

	// ---- mutations -----------------------------------------------------------

	async function refreshGraph() {
		await client.invalidateQueries({ queryKey: ['canvas', canvasId] });
	}

	async function runWorkflowNode(nodeId: number, prompt?: string) {
		try {
			await canvasApi.runNode(canvasId, nodeId, prompt);
			toast.success(t('canvas.runQueued'));
			await refreshGraph();
			await client.invalidateQueries({ queryKey: ['agent-project-jobs'] });
			await client.invalidateQueries({ queryKey: ['playground-jobs'] });
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('canvas.runFailed'));
		}
	}

	async function regenerateCard(nodeId: number, prompt: string) {
		try {
			await canvasApi.regenerate(canvasId, nodeId, prompt);
			toast.success(t('canvas.regenQueued'));
			await client.invalidateQueries({ queryKey: ['agent-project-jobs'] });
			await client.invalidateQueries({ queryKey: ['playground-jobs'] });
			await refreshGraph();
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('canvas.regenFailed'));
		}
	}

	async function duplicateNode(nodeId: number, point?: { x: number; y: number }) {
		try {
			const created = await canvasApi.duplicateNode(canvasId, nodeId);
			if (point && created?.id != null) {
				await canvasApi.patchNode(canvasId, created.id, {
					x: Math.round(point.x),
					y: Math.round(point.y),
				});
			}
			await refreshGraph();
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('canvas.duplicateFailed'));
		}
	}

	async function deleteNodeById(nodeId: number) {
		try {
			await canvasApi.deleteNode(canvasId, nodeId);
			await refreshGraph();
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('canvas.deleteFailed', { count: 1 }));
		}
	}

	async function deleteEdgeById(edgeId: number) {
		try {
			await canvasApi.deleteEdge(canvasId, edgeId);
			await refreshGraph();
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('canvas.edgeDeleteFailed', { count: 1 }));
		}
	}

	async function renameLink(edgeId: number, label: string) {
		try {
			await canvasApi.patchEdge(canvasId, edgeId, { label });
			await refreshGraph();
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('canvas.edgeCreateFailed'));
		}
	}

	async function createDataEdge(source: number, target: number, role: string) {
		try {
			await canvasApi.createEdge(canvasId, {
				src_node_id: source,
				dst_node_id: target,
				kind: 'data',
				dst_role: role,
			});
			await refreshGraph();
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('canvas.edgeCreateFailed'));
		}
	}

	async function createLinkEdge(source: number, target: number, label: string) {
		try {
			await canvasApi.createEdge(canvasId, {
				src_node_id: source,
				dst_node_id: target,
				kind: 'link',
				label,
			});
			await refreshGraph();
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('canvas.edgeCreateFailed'));
		}
	}

	function nodeTitle(id: number): string {
		const n = nodes.find((x) => (x.data as { canvasNodeId?: number }).canvasNodeId === id);
		const title = (n?.data as { title?: string } | undefined)?.title;
		return title ?? String(id);
	}

	async function tidyCanvas() {
		if (tidying) return;
		tidying = true;
		try {
			const res = await canvasApi.tidy(canvasId);
			await refreshGraph();
			toast.success(t('canvas.tidied', { count: res.moved }));
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('canvas.tidyFailed'));
		} finally {
			tidying = false;
		}
	}

	function pointToFlow(clientPoint: { x: number; y: number }): { x: number; y: number } | null {
		if (!containerEl) return null;
		const rect = containerEl.getBoundingClientRect();
		const local = { x: clientPoint.x - rect.left, y: clientPoint.y - rect.top };
		if (flowApi) return flowApi.screenToFlowPosition({ x: local.x, y: local.y });
		return {
			x: (local.x - viewport.x) / viewport.zoom,
			y: (local.y - viewport.y) / viewport.zoom,
		};
	}

	function centerSpawn(size: { w: number; h: number }, clientPoint?: { x: number; y: number }) {
		const existing = nodes.map((n) => ({
			x: n.position.x,
			y: n.position.y,
			w: (n as unknown as { measured?: { width?: number } }).measured?.width ?? 240,
			h: (n as unknown as { measured?: { height?: number } }).measured?.height ?? 170,
		}));
		const origin = clientPoint ? (pointToFlow(clientPoint) ?? undefined) : undefined;
		return spawnPosition(
			viewport,
			{ w: viewW, h: viewH },
			existing,
			size,
			origin ? { x: origin.x + size.w / 2, y: origin.y + size.h / 2 } : undefined,
		);
	}

	async function addWorkflowAt(workflowId: number, clientPoint?: { x: number; y: number }) {
		if (addBusy) return;
		addBusy = true;
		try {
			const pos = centerSpawn({ w: 210, h: 120 }, clientPoint);
			const created = await canvasApi.createNode(canvasId, {
				type: 'workflow',
				workflow_id: workflowId,
				x: pos.x,
				y: pos.y,
			});
			await refreshGraph();
			return created;
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('canvas.nodeCreateFailed'));
			return null;
		} finally {
			addBusy = false;
		}
	}

	async function addStageAt(clientPoint?: { x: number; y: number }) {
		if (addBusy) return;
		addBusy = true;
		try {
			const pos = centerSpawn({ w: 240, h: 230 }, clientPoint);
			await canvasApi.createNode(canvasId, {
				type: 'entity',
				entity_type: 'stage',
				title: '3D Stage',
				x: pos.x,
				y: pos.y,
			});
			await refreshGraph();
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('stage.canvas.createFailed'));
		} finally {
			addBusy = false;
		}
	}

	async function spawnAsset(asset: DrawerAsset) {
		if (!asset.path || (asset.kind !== 'image' && asset.kind !== 'video')) return;
		if (addBusy) return;
		addBusy = true;
		try {
			const pos = centerSpawn({ w: 232, h: 170 });
			await canvasApi.createNode(canvasId, {
				type: asset.kind,
				title: asset.label,
				artifact_path: asset.path,
				x: pos.x,
				y: pos.y,
			});
			await refreshGraph();
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('canvas.nodeCreateFailed'));
		} finally {
			addBusy = false;
		}
	}

	// ---- quick connect -------------------------------------------------------

	function openQuickConnectFromWire(connection: Connection, clientPoint: { x: number; y: number }) {
		const src = connection.source != null ? flowNodeId(connection.source) : null;
		const dst = connection.target != null ? flowNodeId(connection.target) : null;
		if (src == null || dst == null) return;
		if (src === dst) {
			toast.error(t('canvas.selfLoopBlocked'));
			return;
		}
		quickConnect = {
			mode: 'connect',
			x: clientPoint.x,
			y: clientPoint.y,
			sourceNodeId: src,
			targetNodeId: dst,
			sourceTitle: nodeTitle(src),
			targetTitle: nodeTitle(dst),
		};
		contextMenu = null;
	}

	function onFlowConnect(connection: Connection) {
		// The pointerup position is the last tracked pointer (no event on onconnect).
		openQuickConnectFromWire(connection, { x: pointer.x, y: pointer.y });
	}

	function onFlowConnectEnd(
		event: MouseEvent | TouchEvent,
		state: { fromNode?: { id?: string } | null; toNode?: { id?: string } | null },
	) {
		const point =
			'changedTouches' in event && event.changedTouches.length > 0
				? { x: event.changedTouches[0].clientX, y: event.changedTouches[0].clientY }
				: { x: (event as MouseEvent).clientX, y: (event as MouseEvent).clientY };
		if (state?.toNode) return; // completed on a node — onconnect handles it
		const fromId = state?.fromNode?.id != null ? flowNodeId(state.fromNode.id) : null;
		if (fromId == null) return;
		quickConnect = {
			mode: 'drop',
			x: point.x,
			y: point.y,
			sourceNodeId: fromId,
			sourceTitle: nodeTitle(fromId),
		};
		contextMenu = null;
	}

	async function spawnWorkflowFromQuickConnect(workflowId: number) {
		const state = quickConnect;
		if (!state) return;
		const created = await addWorkflowAt(workflowId, { x: state.x, y: state.y });
		if (!created) return;
		const wfName = workflows.find((w) => w.id === workflowId)?.name ?? 'Workflow';
		quickConnect = {
			mode: 'connect',
			x: state.x,
			y: state.y,
			sourceNodeId: state.sourceNodeId,
			targetNodeId: created.id,
			sourceTitle: state.sourceTitle,
			targetTitle: wfName,
		};
	}

	function onPickTarget(targetId: number) {
		const state = quickConnect;
		if (!state) return;
		quickConnect = {
			...state,
			mode: 'connect',
			targetNodeId: targetId,
			targetTitle: nodeTitle(targetId),
		};
	}

	/** Only workflow nodes accept wires — media cards are always sources. */
	function validFlowConnection(connection: { target: string | null }) {
		const dst = connection.target != null ? flowNodeId(connection.target) : null;
		if (dst == null) return false;
		const dstNode = nodes.find((x) => (x.data as { canvasNodeId?: number }).canvasNodeId === dst);
		return dstNode?.type === 'workflow';
	}

	// ---- graph sync (persisted graph → flow nodes/edges) ---------------------

	$effect(() => {
		void syncVersion;
		void stageSignal;
		if (dragInProgress) {
			rebuildPending = true;
			return;
		}
		rebuildPending = false;
		const persisted = graph;
		if (!persisted) {
			loadedGraphAt = 0;
			nodes = [];
			edges = [];
			return;
		}
		loadedGraphAt = Date.now();
		const characters = $assetsQuery.data?.characters ?? [];
		const locations = $assetsQuery.data?.locations ?? [];
		const items = $assetsQuery.data?.items ?? [];
		const scenes = $scenesQuery.data?.scenes ?? [];
		const jobList = jobs;
		const jobById = new Map<number, (typeof jobList)[number]>();
		for (const job of jobList) jobById.set(job.id, job);
		const nodeRunning = new Map<number, boolean>();
		const nodeStatus = new Map<number, string | undefined>();
		for (const n of persisted.nodes) {
			const tracked = n.job_id != null ? jobById.get(n.job_id) : undefined;
			const live = tracked
				? tracked.status === 'running' || tracked.status === 'pending'
				: false;
			nodeRunning.set(n.id, live);
			// A card whose job already settled must stop showing "running" even
			// when the stored status was never flipped (older runs, cancelled
			// jobs): the job list is the authority while it knows the job.
			let status: string | undefined = live ? 'running' : n.status;
			if (!live && tracked) {
				if (tracked.status === 'done' || tracked.status === 'failed') status = tracked.status;
				else if (tracked.status === 'cancelled') status = 'idle';
			}
			nodeStatus.set(n.id, status);
		}
		const liveClipPaths = currentClipPaths(scenes);
		// Rebuilt node objects otherwise drop the `selected` flag, so a graph
		// refetch (e.g. after a drag persists its position) cleared the
		// selection and closed the param dock. Untracked: the effect must not
		// re-run on selection changes.
		const selectedNow = untrack(() => new Set(selectedServerIds));
		edges = [
			...storyEdges(persisted.nodes, scenes),
			...outputEdges(persisted.nodes),
			...storedFlowEdges(persisted.edges, (edge) => void deleteEdgeById(edge.id)),
		];
		nodes = persisted.nodes
			.filter((n) => {
				if (
					(n.type === 'image' || n.type === 'video') &&
					n.artifact_path &&
					liveClipPaths.has(n.artifact_path)
				) {
					return false;
				}
				return true;
			})
			.map((n) => {
				const media = mediaFor(n, characters, locations, items, scenes);
				const clipView =
					n.entity_type === 'clip' && n.entity_id != null
						? clipPresentation(scenes, n.entity_id)
						: null;
				if (n.type === 'entity' && n.entity_type === 'stage') {
					const compId = n.entity_id;
					return {
						id: `cn-${n.id}`,
						type: 'stage' as const,
						position: { x: n.x, y: n.y },
						selected: selectedNow.has(n.id),
						data: {
							canvasNodeId: n.id,
							compositionId: compId,
							title: n.title ?? '3D Stage',
							signal: stageSignal,
							onOpen: () =>
								compId != null ? void goto(`/build-scene?composition=${compId}`) : undefined,
							onSync: () =>
								compId != null ? void goto(`/build-scene?composition=${compId}&action=sync`) : undefined,
							onRecord: () =>
								compId != null ? void goto(`/build-scene?composition=${compId}&action=record`) : undefined,
						},
					};
				}
				if (n.type === 'workflow') {
					const workflowName =
						workflows.find((w) => w.id === n.workflow_id)?.name ?? n.title ?? 'Workflow';
					let storedValues: Record<string, unknown> = {};
					try {
						storedValues = JSON.parse(n.input_values_json || '{}') as Record<string, unknown>;
					} catch {
						storedValues = {};
					}
					const roles = persisted.edges
						.filter((e) => e.dst_node_id === n.id && e.kind === 'data')
						.map((e) => e.dst_role ?? '');
					return {
						id: `cn-${n.id}`,
						type: 'workflow' as const,
						position: { x: n.x, y: n.y },
						selected: selectedNow.has(n.id),
						data: {
							canvasNodeId: n.id,
							// The card's own title (agent-created cards carry the scene
							// name); the workflow name is shown as the secondary line.
							title: (n.title ?? '').trim() || workflowName,
							workflowName,
							workflowId: n.workflow_id ?? 0,
							prompt: longestText(storedValues),
							status: nodeStatus.get(n.id),
							roles: roles.filter((r) => r.length > 0),
							busy: nodeRunning.get(n.id) === true,
							onRun: () => void runWorkflowNode(n.id),
							onDuplicate: () => void duplicateNode(n.id),
							onDelete: () => void deleteNodeById(n.id),
						},
					};
				}
				if (n.type === 'image' || n.type === 'video') {
					const job = n.job_id != null ? jobList.find((row) => row.id === n.job_id) : undefined;
					const fromJob = jobPrompt(job);
					let stored: Record<string, unknown> = {};
					try {
						stored = JSON.parse(n.input_values_json || '{}') as Record<string, unknown>;
					} catch {
						stored = {};
					}
					const title = (n.title ?? 'Artifact').replace(/\s· #\d+$/, '');
					const prompt = fromJob.prompt || longestText(stored) || title;
					const workflowId = n.workflow_id ?? fromJob.workflowId;
					const payloadValues =
						job?.payload?.input_values && typeof job.payload.input_values === 'object'
							? (job.payload.input_values as Record<string, unknown>)
							: {};
					const references = buildMediaReferences({ ...stored, ...payloadValues });
					return {
						id: `cn-${n.id}`,
						type: n.type,
						position: { x: n.x, y: n.y },
						selected: selectedNow.has(n.id),
						data: {
							canvasNodeId: n.id,
							title: n.title ?? 'Artifact',
							artifactPath: n.artifact_path,
							kind: n.type,
							status: nodeStatus.get(n.id),
							prompt,
							workflowId,
							references,
							onPreview: () =>
								openMediaPreview(n.type as 'image' | 'video', n.artifact_path, title),
							onDuplicate: () => void duplicateNode(n.id),
							onDelete: () => void deleteNodeById(n.id),
						},
					};
				}
				const caption = clipView
					? `${clipView.mention} · ${clipView.subtitle}`
					: (n.title ?? 'Untitled');
				const clip =
					n.entity_type === 'clip' && n.entity_id != null
						? scenes.flatMap((scene) => scene.clips ?? []).find((row) => row.id === n.entity_id)
						: undefined;
				const clipPrompt =
					clip?.video_settings?.prompt_draft?.trim() || clip?.description?.trim() || '';
				const clipReferences = buildMediaReferences(
					(clip?.video_settings as { input_values?: Record<string, unknown> } | undefined)
						?.input_values,
				);
				return {
					id: `cn-${n.id}`,
					type: 'entity' as const,
					position: { x: n.x, y: n.y },
					selected: selectedNow.has(n.id),
					data: {
						canvasNodeId: n.id,
						entityType: n.entity_type as 'character' | 'location' | 'item' | 'scene' | 'clip',
						title: clipView?.subtitle ?? n.title ?? 'Untitled',
						mention: clipView?.mention ?? null,
						imagePath: media.imagePath,
						videoPath: media.videoPath,
						prompt: clipPrompt,
						workflowId: clip?.workflow_id ?? null,
						references: clipReferences,
						onPreview: () =>
							media.videoPath
								? openMediaPreview('video', media.videoPath, caption)
								: openMediaPreview('image', media.imagePath, caption),
					},
				};
			});
		queueDockAnchorRefresh();
	});

	// ---- selection, dock, drag, undo ----------------------------------------

	function nodeServerId(node: Node): number | null {
		const id = (node.data as { canvasNodeId?: number }).canvasNodeId;
		return typeof id === 'number' ? id : null;
	}

	let anchorRaf = 0;
	function queueDockAnchorRefresh() {
		if (typeof requestAnimationFrame === 'undefined') return;
		cancelAnimationFrame(anchorRaf);
		anchorRaf = requestAnimationFrame(() => refreshDockAnchor());
	}

	function refreshDockAnchor() {
		const id = selectedServerIds.length === 1 ? selectedServerIds[0] : null;
		if (id == null || !containerEl) {
			dockAnchor = null;
			return;
		}
		const el = containerEl.querySelector(
			`.svelte-flow__node[data-id="cn-${id}"]`,
		) as HTMLElement | null;
		if (!el) {
			dockAnchor = null;
			return;
		}
		const r = el.getBoundingClientRect();
		const c = containerEl.getBoundingClientRect();
		dockAnchor = { x: r.left - c.left, y: r.top - c.top, w: r.width, h: r.height };
	}

	function onSelectionChange(params: { nodes: Node[]; edges: Edge[] }) {
		selectedServerIds = params.nodes
			.map((n) => nodeServerId(n))
			.filter((v): v is number => v != null);
		queueDockAnchorRefresh();
	}

	const dockNode = $derived.by<DockNode | null>(() => {
		if (selectedServerIds.length !== 1) return null;
		const id = selectedServerIds[0];
		const flowNode = nodes.find((n) => (n.data as { canvasNodeId?: number }).canvasNodeId === id);
		if (!flowNode) return null;
		const nodeType = flowNode.type as DockNode['nodeType'] | undefined;
		if (!nodeType || nodeType === 'stage') return null;
		const d = flowNode.data as Record<string, unknown>;
		return {
			canvasNodeId: id,
			title: String(d.title ?? 'Untitled'),
			nodeType,
			entityType: (d.entityType as string | null) ?? null,
			prompt: String(d.prompt ?? ''),
			workflowId: (d.workflowId as number | null) ?? null,
			references: Array.isArray(d.references) ? (d.references as DockNode['references']) : [],
			roles: Array.isArray(d.roles) ? (d.roles as string[]) : [],
			status: typeof d.status === 'string' ? d.status : undefined,
			busy: Boolean(d.busy),
			hasMedia: Boolean(d.artifactPath || d.imagePath || d.videoPath),
		};
	});

	function dockPreview(node: DockNode) {
		const flowNode = nodes.find((n) => (n.data as { canvasNodeId?: number }).canvasNodeId === node.canvasNodeId);
		const d = (flowNode?.data ?? {}) as Record<string, unknown>;
		if (d.artifactPath) {
			openMediaPreview(node.nodeType === 'video' ? 'video' : 'image', String(d.artifactPath), node.title);
		} else if (d.videoPath) {
			openMediaPreview('video', String(d.videoPath), node.title);
		} else if (d.imagePath) {
			openMediaPreview('image', String(d.imagePath), node.title);
		}
	}

	function snapshotPositions(): Record<number, { x: number; y: number }> {
		const out: Record<number, { x: number; y: number }> = {};
		for (const n of nodes) {
			const id = nodeServerId(n);
			if (id != null) out[id] = { x: n.position.x, y: n.position.y };
		}
		return out;
	}

	async function persistNodePosition(node: Node) {
		const canvasNodeId = nodeServerId(node);
		if (canvasNodeId == null) return;
		try {
			await canvasApi.patchNode(canvasId, canvasNodeId, {
				x: node.position.x,
				y: node.position.y,
			});
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('canvas.savePosFailed'));
		}
	}

	async function persistNodePositions(moved: Node[]) {
		await Promise.allSettled(moved.map((n) => persistNodePosition(n)));
	}

	function onNodeDragStart() {
		dragInProgress = true;
		dragBefore = snapshotPositions();
	}

	function onNodeDragStop(e: { targetNode: Node | null; nodes?: Node[] }) {
		dragInProgress = false;
		const moved = e.nodes?.length ? e.nodes : e.targetNode ? [e.targetNode] : [];
		if (moved.length > 0) void persistNodePositions(moved);
		const after = snapshotPositions();
		if (dragBefore && JSON.stringify(dragBefore) !== JSON.stringify(after)) {
			moveUndo = [...moveUndo.slice(-29), dragBefore];
			moveRedo = [];
		}
		dragBefore = null;
		if (rebuildPending) {
			void refreshGraph();
			rebuildPending = false;
		}
		queueDockAnchorRefresh();
	}

	async function restorePositions(snap: Record<number, { x: number; y: number }>) {
		nodes = nodes.map((n) => {
			const id = nodeServerId(n);
			const p = id != null ? snap[id] : undefined;
			return p ? ({ ...n, position: { x: p.x, y: p.y } } as Node) : n;
		});
		await Promise.allSettled(
			Object.entries(snap).map(([id, p]) => canvasApi.patchNode(canvasId, Number(id), p)),
		);
		queueDockAnchorRefresh();
	}

	function undoMove() {
		const snap = moveUndo[moveUndo.length - 1];
		if (!snap) return;
		moveUndo = moveUndo.slice(0, -1);
		moveRedo = [...moveRedo, snapshotPositions()];
		void restorePositions(snap);
	}

	function redoMove() {
		const snap = moveRedo[moveRedo.length - 1];
		if (!snap) return;
		moveRedo = moveRedo.slice(0, -1);
		moveUndo = [...moveUndo, snapshotPositions()];
		void restorePositions(snap);
	}

	// ---- deletion (Svelte Flow Delete key path) ------------------------------

	async function onBeforeDeleteCanvas({ nodes: doomed }: { nodes: Node[] }): Promise<boolean> {
		const blocked = doomed.filter(
			(n) =>
				n.type === 'entity' ||
				n.type === 'stage' ||
				(n.data as { status?: string }).status === 'running' ||
				(n.data as { status?: string }).status === 'queued',
		);
		if (blocked.length > 0) {
			toast.error(t('canvas.deleteBlocked', { count: blocked.length }));
			return false;
		}
		return true;
	}

	async function onDeleteCanvas({ nodes: doomed, edges: doomedEdges }: { nodes: Node[]; edges: Edge[] }) {
		const edgeIds = doomedEdges
			.map((e) => (e.data as { storedEdgeId?: number } | undefined)?.storedEdgeId)
			.filter((id): id is number => id != null);
		if (edgeIds.length > 0) {
			const results = await Promise.allSettled(
				edgeIds.map((id) => canvasApi.deleteEdge(canvasId, id)),
			);
			await refreshGraph();
			const failed = results.filter((r) => r.status === 'rejected').length;
			if (failed > 0) toast.error(t('canvas.edgeDeleteFailed', { count: failed }));
			if (doomed.length === 0) return;
		}
		const ids = doomed.map(nodeServerId).filter((id): id is number => id != null);
		if (ids.length === 0) return;
		let fileDeletedCount = 0;
		let keptCount = 0;
		const results = await Promise.allSettled(ids.map((id) => canvasApi.deleteNode(canvasId, id)));
		for (const r of results) {
			if (r.status === 'fulfilled') {
				if (r.value.file_deleted) fileDeletedCount++;
				else keptCount++;
			}
		}
		await refreshGraph();
		const failed = results.filter((r) => r.status === 'rejected').length;
		if (failed > 0) {
			toast.error(t('canvas.deleteFailed', { count: failed }));
			return;
		}
		if (fileDeletedCount > 0 && keptCount > 0) {
			toast.success(t('canvas.deletedMixed', { files: fileDeletedCount, kept: keptCount }));
		} else if (fileDeletedCount > 0) {
			toast.success(t('canvas.deletedWithFile', { count: fileDeletedCount }));
		} else {
			toast.success(t('canvas.deletedCardOnly', { count: keptCount }));
		}
	}

	// ---- multi-select actions ------------------------------------------------

	function onAlign(mode: AlignMode) {
		const selected = nodes.filter((n) => selectedServerIds.includes(nodeServerId(n) ?? -1));
		if (selected.length < 2) return;
		const rects = selected.map((n) => ({
			id: n.id,
			x: n.position.x,
			y: n.position.y,
			w: (n as unknown as { measured?: { width?: number } }).measured?.width ?? 232,
			h: (n as unknown as { measured?: { height?: number } }).measured?.height ?? 160,
		}));
		const next = alignNodes(rects, mode);
		const persisted: Array<Promise<unknown>> = [];
		nodes = nodes.map((n) => {
			const p = next[n.id];
			if (!p) return n;
			const id = nodeServerId(n);
			if (id != null) persisted.push(canvasApi.patchNode(canvasId, id, p).catch(() => undefined));
			return { ...n, position: { x: p.x, y: p.y } } as Node;
		});
		void Promise.allSettled(persisted);
		queueDockAnchorRefresh();
	}

	async function runSelected() {
		const workflowIds = nodes
			.filter(
				(n) => selectedServerIds.includes(nodeServerId(n) ?? -1) && n.type === 'workflow',
			)
			.map((n) => nodeServerId(n))
			.filter((id): id is number => id != null);
		if (workflowIds.length === 0) {
			toast.info(t('canvas.runSelectedNone'));
			return;
		}
		for (const id of workflowIds) {
			try {
				await canvasApi.runNode(canvasId, id);
			} catch (err) {
				toast.error(err instanceof Error ? err.message : t('canvas.runFailed'));
				break;
			}
		}
		toast.success(t('canvas.runQueued'));
		await refreshGraph();
		await client.invalidateQueries({ queryKey: ['agent-project-jobs'] });
		await client.invalidateQueries({ queryKey: ['playground-jobs'] });
	}

	const selectedDuplicableIds = $derived(
		nodes
			.filter(
				(n) =>
					selectedServerIds.includes(nodeServerId(n) ?? -1) &&
					(n.type === 'workflow' || n.type === 'image' || n.type === 'video'),
			)
			.map((n) => nodeServerId(n))
			.filter((id): id is number => id != null),
	);

	async function duplicateSelected() {
		for (const id of selectedDuplicableIds) {
			try {
				await canvasApi.duplicateNode(canvasId, id);
			} catch (err) {
				toast.error(err instanceof Error ? err.message : t('canvas.duplicateFailed'));
				break;
			}
		}
		await refreshGraph();
	}

	async function deleteSelected() {
		const deletable = selectedServerIds.filter((id) => {
			const n = nodes.find((x) => nodeServerId(x) === id);
			return n && n.type !== 'entity' && n.type !== 'stage';
		});
		if (deletable.length < selectedServerIds.length) {
			toast.error(t('canvas.deleteBlocked', { count: selectedServerIds.length - deletable.length }));
			if (deletable.length === 0) return;
		}
		await Promise.allSettled(deletable.map((id) => canvasApi.deleteNode(canvasId, id)));
		await refreshGraph();
	}

	function clearSelection() {
		nodes = nodes.map((n) => (n.selected ? ({ ...n, selected: false } as Node) : n));
		edges = edges.map((e) => (e.selected ? ({ ...e, selected: false } as Edge) : e));
		selectedServerIds = [];
		dockAnchor = null;
	}

	async function focusNode(nodeId: number) {
		const target = nodes.find((n) => nodeServerId(n) === nodeId);
		if (!target) return;
		const w = (target as unknown as { measured?: { width?: number } }).measured?.width ?? 232;
		const h = (target as unknown as { measured?: { height?: number } }).measured?.height ?? 170;
		const cx = target.position.x + w / 2;
		const cy = target.position.y + h / 2;
		const zoom = Math.max(0.6, Math.min(1.2, viewport.zoom));
		nodes = nodes.map((n) => ({ ...n, selected: nodeServerId(n) === nodeId } as Node));
		selectedServerIds = [nodeId];
		await flowApi?.setViewport(
			{ x: viewW / 2 - cx * zoom, y: viewH / 2 - cy * zoom, zoom },
			{ duration: 220 },
		);
		queueDockAnchorRefresh();
	}

	function zoomStep(dir: 1 | -1) {
		if (dir > 0) void flowApi?.zoomIn();
		else void flowApi?.zoomOut();
	}

	function setZoom(zoom: number) {
		const z = Math.min(4, Math.max(0.05, zoom));
		const cx = viewW / 2;
		const cy = viewH / 2;
		const next = { x: cx - ((cx - viewport.x) / viewport.zoom) * z, y: cy - ((cy - viewport.y) / viewport.zoom) * z, zoom: z };
		viewport = next;
		void flowApi?.setViewport(next, { duration: 140 });
	}

	function fitView() {
		void flowApi?.fitView({ padding: 0.2, duration: 220 });
	}

	// ---- context menus -------------------------------------------------------

	function onPaneContextMenu({ event }: { event: MouseEvent }) {
		event.preventDefault();
		quickConnect = null;
		contextMenu = { kind: 'pane', x: event.clientX, y: event.clientY };
	}

	function onNodeContextMenu({ node, event }: { node: Node; event: MouseEvent }) {
		event.preventDefault();
		quickConnect = null;
		const id = nodeServerId(node);
		if (id == null) return;
		const d = node.data as Record<string, unknown>;
		const nodeType = (node.type ?? 'entity') as 'entity' | 'image' | 'video' | 'workflow' | 'stage';
		contextMenu = {
			kind: 'node',
			x: event.clientX,
			y: event.clientY,
			nodeId: id,
			nodeType,
			entityType: (d.entityType as string | null) ?? null,
			status: typeof d.status === 'string' ? d.status : undefined,
			canRegenerate: Boolean(
				d.workflowId != null &&
					(nodeType === 'image' ||
						nodeType === 'video' ||
						d.entityType === 'clip' ||
						d.entityType === 'scene'),
			),
			canDuplicate: nodeType === 'workflow' || nodeType === 'image' || nodeType === 'video',
		};
	}

	function onEdgeContextMenu({ edge, event }: { edge: Edge; event: MouseEvent }) {
		const data = edge.data as { storedEdgeId?: number; edgeKind?: 'data' | 'link'; label?: string } | undefined;
		if (!data?.storedEdgeId) return;
		event.preventDefault();
		quickConnect = null;
		contextMenu = {
			kind: 'edge',
			x: event.clientX,
			y: event.clientY,
			edgeId: data.storedEdgeId,
			edgeKind: data.edgeKind ?? 'data',
			label: data.label ?? '',
		};
	}

	function onSelectionContextMenu({ nodes: sel, event }: { nodes: Node[]; event: MouseEvent }) {
		if (sel.length < 2) return;
		event.preventDefault();
		quickConnect = null;
		contextMenu = { kind: 'selection', x: event.clientX, y: event.clientY, count: sel.length };
	}

	function regenerateFromMenu(nodeId: number) {
		const flowNode = nodes.find((n) => nodeServerId(n) === nodeId);
		const prompt = String((flowNode?.data as { prompt?: string } | undefined)?.prompt ?? '').trim();
		if (!prompt) {
			toast.error(t('canvas.noPromptForRegenerate'));
			return;
		}
		void regenerateCard(nodeId, prompt);
	}

	async function pasteClipboard(clientPoint?: { x: number; y: number }) {
		if (!clipboard) return;
		const point = clientPoint ? pointToFlow(clientPoint) : null;
		await duplicateNode(
			clipboard.nodeId,
			point ? { x: Math.max(0, point.x - 110), y: Math.max(0, point.y - 60) } : undefined,
		);
	}

	// ---- keyboard shortcuts --------------------------------------------------

	$effect(() => {
		const isTyping = (target: EventTarget | null) => {
			const el = target as HTMLElement | null;
			return Boolean(
				el &&
					(el.tagName === 'INPUT' ||
						el.tagName === 'TEXTAREA' ||
						el.tagName === 'SELECT' ||
						el.isContentEditable),
			);
		};
		const onKeyDown = (e: KeyboardEvent) => {
			if (isTyping(e.target)) return;
			const mod = e.metaKey || e.ctrlKey;
			const key = e.key.toLowerCase();
			if (key === 'escape') {
				contextMenu = null;
				quickConnect = null;
				drawer = null;
				clearSelection();
				return;
			}
			if (e.key === 'Delete' || e.key === 'Backspace') {
				if (selectedServerIds.length > 1) {
					e.preventDefault();
					void deleteSelected();
				}
				return;
			}
			if (mod && key === 'z') {
				e.preventDefault();
				if (e.shiftKey) redoMove();
				else undoMove();
				return;
			}
			if (mod && key === 'y') {
				e.preventDefault();
				redoMove();
				return;
			}
			if (mod && key === 'd') {
				e.preventDefault();
				void duplicateSelected();
				return;
			}
			if (mod && key === 'c') {
				const id = selectedServerIds.find((sid) => {
					const n = nodes.find((x) => nodeServerId(x) === sid);
					return n && (n.type === 'image' || n.type === 'video' || n.type === 'workflow');
				});
				if (id != null) clipboard = { nodeId: id, title: nodeTitle(id) };
				return;
			}
			if (mod && key === 'v') {
				e.preventDefault();
				void pasteClipboard();
				return;
			}
			if (mod && (e.key === '0' || key === '0')) {
				e.preventDefault();
				fitView();
				return;
			}
			if (mod && e.key === '1') {
				e.preventDefault();
				setZoom(1);
				return;
			}
			if (mod && (e.key === '=' || e.key === '+')) {
				e.preventDefault();
				zoomStep(1);
				return;
			}
			if (mod && e.key === '-') {
				e.preventDefault();
				zoomStep(-1);
				return;
			}
			if (mod) return;
		};
		window.addEventListener('keydown', onKeyDown);
		return () => {
			window.removeEventListener('keydown', onKeyDown);
		};
	});

	$effect(() => {
		void selectedServerIds;
		void viewport.x;
		void viewport.y;
		void viewport.zoom;
		void nodes;
		queueDockAnchorRefresh();
	});

	// ---- drawer data ---------------------------------------------------------

	const drawerNodes = $derived<DrawerNode[]>(
		(graph?.nodes ?? []).map((n) => ({
			id: n.id,
			title: n.title ?? 'Untitled',
			type: n.type as DrawerNode['type'],
			entityType: n.entity_type,
			status: n.status,
		})),
	);

	const drawerAssets = $derived.by<DrawerAsset[]>(() => {
		if (!projectId) return [];
		const chars = $assetsQuery.data?.characters ?? [];
		const locations = $assetsQuery.data?.locations ?? [];
		const items = $assetsQuery.data?.items ?? [];
		const scenes = $scenesQuery.data?.scenes ?? [];
		const out: DrawerAsset[] = [];
		for (const c of chars) {
			const path = c.sheet_path ?? c.portrait_path;
			if (path) out.push({ id: `character-${c.id}`, label: c.name, sub: 'character', path, kind: 'image' });
		}
		for (const l of locations) {
			if (l.reference_image_path)
				out.push({ id: `location-${l.id}`, label: l.name, sub: 'location', path: l.reference_image_path, kind: 'image' });
		}
		for (const i of items) {
			if (i.reference_image_path)
				out.push({ id: `item-${i.id}`, label: i.name, sub: 'item', path: i.reference_image_path, kind: 'image' });
		}
		for (const s of scenes) {
			if (s.env_image_path)
				out.push({ id: `scene-${s.id}`, label: `Scene ${s.order_index}`, sub: 'scene', path: s.env_image_path, kind: 'image' });
			for (const clip of s.clips ?? []) {
				if (clip.clip_path)
					out.push({
						id: `clip-${clip.id}`,
						label: `#${s.order_index}.${clip.order_index}`,
						sub: 'clip',
						path: clip.clip_path,
						kind: /\.(mp4|webm)$/i.test(clip.clip_path) ? 'video' : 'image',
					});
			}
		}
		// Captures from the Director Desk (stage captures sync into the library).
		for (const cap of stageCaptures) {
			if (!cap.file_path) continue;
			out.push({
				id: `capture-${cap.id}`,
				label: cap.label ?? 'Capture',
				sub: 'capture',
				path: cap.file_path,
				kind: cap.kind,
			});
		}
		return out;
	});

	// Stage captures for the Asset library drawer (loaded lazily when it opens).
	let capturesLoaded = false;
	$effect(() => {
		if (drawer !== 'assets' || capturesLoaded) return;
		capturesLoaded = true;
		void (async () => {
			try {
				const comps = await stageApi.listCompositions();
				const pages = await Promise.all(comps.map((c) => stageApi.listCaptures(c.id)));
				stageCaptures = pages.flat();
			} catch {
				stageCaptures = [];
			}
		})();
	});

	const quickTargets = $derived(
		nodes
			.filter((n) => n.type === 'workflow')
			.map((n) => ({ id: nodeServerId(n) ?? 0, title: nodeTitle(nodeServerId(n) ?? 0) }))
			.filter((x) => x.id > 0),
	);

	const quickState = $derived<QuickConnectState | null>(quickConnect);
</script>

<main
	bind:this={containerEl}
	bind:clientWidth={viewW}
	bind:clientHeight={viewH}
	class="flow-panel pan-hand"
	onpointermove={(e) => {
		pointer = { x: e.clientX, y: e.clientY };
	}}
	onpointerdown={(e) => {
		const target = e.target as HTMLElement | null;
		if (target?.closest('.cv-drawer, .cv-rail, .cv-bottombar, .cv-topbar, .cv-dock, .cv-multiselect, .cv-menu, .cv-quick')) {
			return;
		}
		if (drawer) drawer = null;
		contextMenu = null;
	}}
	data-testid="canvas-workspace"
>
	{#if graph}
		<CanvasTopBar
			canvas={graph.canvas}
			{activeSession}
			{running}
			{linkableProjects}
			{jobs}
			busy={busy || addBusy}
			{tidying}
			{onRename}
			{onUnlink}
			{onLink}
			onAddStage={() => void addStageAt()}
			onTidy={() => void tidyCanvas()}
		/>
	{/if}

	<div class="flow-stage">
		<SvelteFlow
			bind:nodes
			bind:edges
			bind:viewport
			onmove={(_event, vp) => onViewportInput(vp)}
			{nodeTypes}
			{edgeTypes}
			connectionLineComponent={FlowingConnectionLine as never}
			nodesConnectable={true}
			isValidConnection={validFlowConnection}
			onconnect={onFlowConnect}
			onconnectend={onFlowConnectEnd}
			onpanecontextmenu={onPaneContextMenu}
			onnodecontextmenu={onNodeContextMenu}
			onedgecontextmenu={onEdgeContextMenu}
			onselectioncontextmenu={onSelectionContextMenu}
			onselectionchange={onSelectionChange}
			colorMode="dark"
			minZoom={0.05}
			maxZoom={4}
			{initialViewport}
			fitView={initialViewport === undefined}
			panOnDrag={true}
			onnodedragstart={onNodeDragStart}
			onnodedragstop={onNodeDragStop}
			deleteKey={['Backspace', 'Delete']}
			onbeforedelete={onBeforeDeleteCanvas}
			ondelete={onDeleteCanvas}
			onmoveend={(_event, vp) => scheduleViewportSave(vp)}
			oninit={assertViewportOnInit}
		>
			<FlowBridge onready={(api) => (flowApi = api)} />
			<Background variant={BackgroundVariant.Dots} gap={26} size={1} />
			{#if minimap}
				<MiniMap />
			{/if}
			{#if nodes.length === 0 && !graphLoading}
				<Panel position="top-center">
					<div class="canvas-empty-hint">
						<strong>{t('canvas.emptyBoard')}</strong>
						<span>{t('canvas.emptyHint')}</span>
					</div>
				</Panel>
			{/if}
		</SvelteFlow>

		<CanvasToolRail
			active={drawer}
			counts={{ nodes: drawerNodes.length }}
			onSelect={(id) => {
				drawer = id;
				contextMenu = null;
			}}
		/>
		<CanvasDrawers
			{drawer}
			nodes={drawerNodes}
			assets={drawerAssets}
			{workflows}
			{minimap}
			onClose={() => (drawer = null)}
			onFocusNode={(id) => void focusNode(id)}
			onSpawnAsset={(asset) => void spawnAsset(asset)}
			onAddWorkflow={(id) => void addWorkflowAt(id)}
			onAddStage={() => void addStageAt()}
			onTidy={() => void tidyCanvas()}
			onFit={fitView}
			onToggleMinimap={() => (minimap = !minimap)}
		/>

		<CanvasBottomBar
			zoom={viewport.zoom}
			{minimap}
			{tidying}
			nodeCount={nodes.length}
			onZoom={setZoom}
			onZoomStep={zoomStep}
			onFit={fitView}
			onTidy={() => void tidyCanvas()}
			onToggleMinimap={() => (minimap = !minimap)}
		/>

		<MultiSelectBar
			count={selectedServerIds.length}
			onAlign={onAlign}
			onRunSelected={() => void runSelected()}
			onDuplicateSelected={() => void duplicateSelected()}
			onDeleteSelected={() => void deleteSelected()}
			onClearSelection={clearSelection}
		/>

		<NodeParamDock
			node={dockNode}
			anchor={dockAnchor}
			viewport={{ w: viewW, h: viewH }}
			onClose={clearSelection}
			onGenerate={(node, prompt) => void runWorkflowNode(node.canvasNodeId, prompt)}
			onRegenerate={(node, prompt) => void regenerateCard(node.canvasNodeId, prompt)}
			onSendToAgent={(prompt) => onSendToAgent(prompt)}
			onPreview={dockPreview}
		/>

		<CanvasContextMenu
			menu={contextMenu}
			viewport={{ w: viewW, h: viewH }}
			{workflows}
			hasClipboard={clipboard != null}
			onClose={() => (contextMenu = null)}
			onAddWorkflowAt={(wfId, point) => {
				contextMenu = null;
				void addWorkflowAt(wfId, point);
			}}
			onAddStageAt={(point) => {
				contextMenu = null;
				void addStageAt(point);
			}}
			onPaste={(point) => {
				contextMenu = null;
				void pasteClipboard(point);
			}}
			onTidy={() => {
				contextMenu = null;
				void tidyCanvas();
			}}
			onFit={() => {
				contextMenu = null;
				fitView();
			}}
			onRunNode={(id) => {
				contextMenu = null;
				void runWorkflowNode(id);
			}}
			onRegenerateNode={(id) => {
				contextMenu = null;
				regenerateFromMenu(id);
			}}
			onDuplicateNode={(id) => {
				contextMenu = null;
				void duplicateNode(id);
			}}
			onDeleteNode={(id) => {
				contextMenu = null;
				void deleteNodeById(id);
			}}
			onDuplicateSelection={() => {
				contextMenu = null;
				void duplicateSelected();
			}}
			onDeleteSelection={() => {
				contextMenu = null;
				void deleteSelected();
			}}
			onDeleteEdge={(id) => {
				contextMenu = null;
				void deleteEdgeById(id);
			}}
			onRenameLink={(id, label) => {
				contextMenu = null;
				void renameLink(id, label);
			}}
		/>
	</div>

	<QuickConnectMenu
		state={quickState}
		{workflows}
		targets={quickTargets}
		viewport={{ w: viewW, h: viewH }}
		onClose={() => (quickConnect = null)}
		onPickRole={(source, target, role) => {
			quickConnect = null;
			void createDataEdge(source, target, role);
		}}
		onPickLink={(source, target, label) => {
			quickConnect = null;
			void createLinkEdge(source, target, label);
		}}
		onSpawnWorkflow={(wfId) => void spawnWorkflowFromQuickConnect(wfId)}
		onPickTarget={onPickTarget}
		onAddStage={() => {
			quickConnect = null;
			void addStageAt();
		}}
	/>

	{#if preview}
		<ImageLightbox
			src={preview.src}
			kind={preview.kind}
			alt={preview.caption}
			caption={preview.caption}
			onClose={() => (preview = null)}
		/>
	{/if}
</main>

<style>
	.flow-panel {
		flex: 1;
		min-width: 0;
		position: relative;
		display: flex;
		flex-direction: column;
		overflow: hidden;
		background: var(--bg-primary);
	}
	.flow-panel.pan-hand {
		cursor: grab;
	}
	.flow-stage {
		position: relative;
		flex: 1;
		min-height: 0;
	}
	.flow-stage :global(.svelte-flow) {
		background: transparent;
	}
	.flow-stage :global(.svelte-flow__node) {
		font-family: inherit;
	}
	.flow-stage :global(.svelte-flow__edge-path) {
		stroke-linecap: round;
	}
	.flow-stage :global(.svelte-flow__connection-path) {
		stroke: #7dd3fc;
		stroke-width: 1.8px;
	}
	.flow-stage :global(.cv-connection-line .flow) {
		stroke: #22d3ee;
		stroke-width: 2.2px;
		stroke-dasharray: 6 8;
		animation: cv-flow 0.7s linear infinite;
	}
	@keyframes cv-flow {
		to {
			stroke-dashoffset: -14;
		}
	}
	.flow-stage :global(.cv-edge-chip) {
		position: absolute;
		pointer-events: all;
		display: inline-flex;
		align-items: center;
		gap: 4px;
		padding: 1px 4px 1px 8px;
		border-radius: 999px;
		font-size: 10px;
		font-weight: 600;
		color: var(--text-primary);
		background: var(--bg-elevated);
		border: 1px solid color-mix(in srgb, var(--cv-edge-color, #8b87c9) 65%, transparent);
		white-space: nowrap;
		box-shadow: 0 2px 8px rgba(0, 0, 0, 0.35);
	}
	.flow-stage :global(.cv-edge-chip.link) {
		border-style: dashed;
	}
	.flow-stage :global(.cv-edge-chip .del) {
		display: none;
		width: 16px;
		height: 16px;
		border: 0;
		border-radius: 50%;
		background: transparent;
		color: var(--text-secondary);
		cursor: pointer;
		line-height: 1;
		padding: 0;
	}
	.flow-stage :global(.cv-edge-chip:hover .del),
	.flow-stage :global(.cv-edge-chip.selected .del) {
		display: inline-flex;
		align-items: center;
		justify-content: center;
	}
	.flow-stage :global(.cv-edge-chip .del:hover) {
		color: #e5697a;
	}
	.canvas-empty-hint {
		display: flex;
		flex-direction: column;
		align-items: center;
		gap: 4px;
		padding: 14px 18px;
		background: color-mix(in srgb, var(--bg-elevated) 88%, transparent);
		border: 1px solid var(--border);
		border-radius: 12px;
		color: var(--text-secondary);
		font-size: 12px;
		pointer-events: none;
	}
	.canvas-empty-hint strong {
		color: var(--text-primary);
		font-size: 13px;
	}
</style>
