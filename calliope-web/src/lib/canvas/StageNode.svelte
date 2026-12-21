<script lang="ts">
	/**
	 * Canvas "3D Stage" card — an entity node (entity_type='stage', entity_id
	 * = the stage composition id) showing the Director Desk's latest capture.
	 * Open / Sync cams / Record A→B navigate into the desk; Sync and Record run
	 * there (the 3D engine does the rendering) and post artifact cards back to
	 * this canvas, wired from this card.
	 */
	import { Handle, Position, type Node, type NodeProps } from '@xyflow/svelte';
	import { t } from '$lib/i18n.svelte';
	import { fileUrlForPath, stageApi, type StageCapture, type StageComposition } from '$lib/stage/api';

	interface StageNodeData extends Record<string, unknown> {
		canvasNodeId: number;
		compositionId: number | null;
		title: string;
		/** Bumped by the canvas page on shot.* SSE so the card refetches. */
		signal?: number;
		onOpen: () => void;
		onSync: () => void;
		onRecord: () => void;
	}

	type StageNode = Node<StageNodeData, 'stage'>;

	let { data }: NodeProps<StageNode> = $props();

	let comp = $state<StageComposition | null>(null);
	let captures = $state<StageCapture[]>([]);
	let loading = $state(false);

	$effect(() => {
		void data.signal;
		const id = data.compositionId;
		if (id == null) return;
		void load(id);
	});

	async function load(id: number) {
		loading = true;
		try {
			const [composition, list] = await Promise.all([
				stageApi.getComposition(id),
				stageApi.listCaptures(id),
			]);
			comp = composition;
			captures = list;
		} catch {
			/* keep the last good state */
		} finally {
			loading = false;
		}
	}

	const latestImage = $derived(captures.find((c) => c.kind === 'image' && c.file_path) ?? null);
	const cameraCount = $derived(comp?.scene.cameras?.length ?? 0);
	const actorCount = $derived(comp?.scene.actors?.length ?? 0);
	const snapshotCount = $derived(captures.length);
</script>

<div class="stage-node" role="group" data-testid="stage-card">
	<Handle type="source" position={Position.Right} id="asset" />
	<header>
		<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true">
			<path d="M2 3h12v4H2zM4 12h8M5 7v5M11 7v5" />
		</svg>
		<span class="title" title={data.title}>{data.title}</span>
		{#if loading}
			<span class="meta">…</span>
		{/if}
	</header>
	<div class="media">
		{#if latestImage?.file_path}
			<img src={fileUrlForPath(latestImage.file_path)} alt={data.title} />
		{:else}
			<span class="placeholder">{t('stage.canvas.cardHint')}</span>
		{/if}
		{#if snapshotCount > 0}
			<span class="out-kind">{snapshotCount}</span>
		{/if}
	</div>
	<div class="stat-row">
		{t('stage.canvas.meta', { cameras: cameraCount, actors: actorCount })}
	</div>
	<div class="actions nodrag">
		<button type="button" class="primary" data-testid="stage-card-open" onclick={data.onOpen}>
			{t('stage.canvas.openDesk')}
		</button>
		<button type="button" data-testid="stage-card-sync" onclick={data.onSync}>
			{t('stage.canvas.syncCams')}
		</button>
		<button type="button" data-testid="stage-card-record" onclick={data.onRecord}>
			{t('stage.canvas.recordAB')}
		</button>
	</div>
</div>

<style>
	.stage-node {
		position: relative;
		width: 300px;
		background: var(--bg-surface);
		border: 1px solid var(--border);
		border-radius: 14px;
		overflow: visible;
		transition: border-color 0.15s;
	}
	.stage-node:hover {
		border-color: #3a3a44;
	}
	:global(.svelte-flow__node.selected) .stage-node {
		border-color: var(--accent);
		box-shadow:
			0 0 0 1px var(--accent),
			0 0 40px var(--accent-glow);
	}
	header {
		display: flex;
		align-items: center;
		gap: 8px;
		padding: 9px 12px;
		color: var(--text-secondary);
	}
	.title {
		flex: 1;
		min-width: 0;
		font-size: 12.5px;
		font-weight: 500;
		color: var(--text-primary);
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.meta {
		font-size: 11px;
		color: var(--text-muted);
	}
	.stage-node :global(.svelte-flow__handle) {
		width: 8px;
		height: 8px;
		background: #8b87c9;
		border: none;
	}
	.media {
		position: relative;
		height: 132px;
		background: linear-gradient(160deg, #13151e, #0b0d16);
		display: flex;
		align-items: center;
		justify-content: center;
		overflow: hidden;
	}
	.media img {
		width: 100%;
		height: 100%;
		object-fit: cover;
		display: block;
	}
	.placeholder {
		padding: 0 18px;
		text-align: center;
		font-size: 10.5px;
		line-height: 1.4;
		color: var(--text-muted);
	}
	.out-kind {
		position: absolute;
		right: 10px;
		bottom: 8px;
		font-size: 9px;
		font-weight: 600;
		color: var(--text-muted);
		background: rgba(0, 0, 0, 0.55);
		padding: 1px 6px;
		border-radius: 999px;
	}
	.stat-row {
		padding: 6px 12px;
		font-size: 11px;
		color: var(--text-muted);
		border-top: 1px solid var(--border);
	}
	.actions {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
		padding: 8px 10px 10px;
	}
	.actions button {
		flex: 1 1 0;
		min-width: 0;
		height: 26px;
		padding: 0 6px;
		border-radius: 7px;
		border: 1px solid var(--border);
		background: transparent;
		color: var(--text-secondary);
		font-size: 10.5px;
		font-weight: 600;
		cursor: pointer;
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	.actions button:hover {
		color: var(--text-primary);
		background: var(--bg-elevated);
	}
	.actions button.primary {
		flex: 1 1 100%;
		background: var(--accent);
		border-color: transparent;
		color: #06121c;
	}
</style>
