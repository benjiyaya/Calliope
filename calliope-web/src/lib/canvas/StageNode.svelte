<script lang="ts">
	/**
	 * Canvas "3D Stage" card — an entity node (entity_type='stage', entity_id
	 * = the stage composition id) showing the Director Desk's latest capture.
	 * Open / Sync cams / Record A→B navigate into the desk; Sync and Record run
	 * there (the 3D engine does the rendering) and post artifact cards back to
	 * this canvas, wired from this card.
	 */
	import type { Node, NodeProps } from '@xyflow/svelte';
	import { t } from '$lib/i18n.svelte';
	import { fileUrlForPath, stageApi, type StageCapture, type StageComposition } from '$lib/stage/api';
	import NodeFrame from './NodeFrame.svelte';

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

	let { data, selected }: NodeProps<StageNode> = $props();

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

<NodeFrame
	nodeId={data.canvasNodeId}
	testId="stage-card"
	title={data.title}
	kind="stage"
	kindLabel="3D stage"
	{selected}
	busy={loading}
	sizeLabel={snapshotCount > 0 ? String(snapshotCount) : null}
	sourceHandleId="asset"
>
	<div class="stage-media">
		{#if latestImage?.file_path}
			<img src={fileUrlForPath(latestImage.file_path)} alt={data.title} />
		{:else}
			<span class="placeholder">{t('stage.canvas.cardHint')}</span>
		{/if}
	</div>
	{#snippet footer()}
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
	{/snippet}
</NodeFrame>

<style>
	.stage-media {
		height: 132px;
		background: linear-gradient(160deg, #13151e, #0b0d16);
		display: flex;
		align-items: center;
		justify-content: center;
		overflow: hidden;
	}
	.stage-media img {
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
	.stat-row {
		font-size: 11px;
		color: var(--text-muted);
		padding: 2px 0 8px;
	}
	.actions {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
		padding-bottom: 2px;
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
		color: #fff;
	}
</style>
