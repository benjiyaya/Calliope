<script lang="ts">
	import type { Node, NodeProps } from '@xyflow/svelte';
	import SafeMedia from '$lib/components/SafeMedia.svelte';
	import NodeFrame from './NodeFrame.svelte';
	import { assetUrl } from '$lib/api';

	interface EntityNodeData extends Record<string, unknown> {
		canvasNodeId: number;
		entityType: 'character' | 'location' | 'item' | 'scene' | 'clip';
		title: string;
		/** `#3.2` — the mention token for a clip card. Absent on other entities. */
		mention?: string | null;
		imagePath: string | null;
		videoPath: string | null;
		onPreview?: () => void;
		onDelete?: () => void;
	}

	type EntityNode = Node<EntityNodeData, 'entity'>;

	let { data, selected }: NodeProps<EntityNode> = $props();

	const posterSrc = $derived(assetUrl(data.imagePath));
	// '#t=0.1' media fragment paints the first frame (same trick as ClipMonitor).
	const videoSrc = $derived(data.videoPath ? assetUrl(data.videoPath) + '#t=0.1' : null);
	const clipCard = $derived(data.entityType === 'clip');
</script>

<NodeFrame
	nodeId={data.canvasNodeId}
	title={data.title}
	kind="entity"
	kindLabel={data.mention ?? data.entityType}
	{selected}
	sourceHandleId={clipCard ? null : 'asset'}
	targetHandleId={clipCard ? 'clip' : null}
	targetConnectable={false}
	onOpen={() => data.onPreview?.()}
	onDelete={data.onDelete}
>
	<div class="entity-media">
		{#if videoSrc && posterSrc}
			<SafeMedia class="media-el" src={posterSrc} alt={data.title} kind="image" controls={false} />
		{:else if videoSrc}
			<video class="media-el" src={videoSrc} muted playsinline preload="metadata"></video>
		{:else if posterSrc}
			<SafeMedia class="media-el" src={posterSrc} alt={data.title} kind="image" controls={false} />
		{:else}
			<span class="placeholder">{data.entityType}</span>
		{/if}
	</div>
</NodeFrame>

<style>
	.entity-media {
		height: 132px;
		background: var(--bg-elevated);
		display: flex;
		align-items: center;
		justify-content: center;
		overflow: hidden;
	}
	.entity-media :global(.media-el),
	.media-el {
		width: 100%;
		height: 100%;
		object-fit: cover;
		display: block;
	}
	.placeholder {
		font-size: 10px;
		letter-spacing: 0.08em;
		text-transform: uppercase;
		color: var(--text-muted);
	}
</style>
