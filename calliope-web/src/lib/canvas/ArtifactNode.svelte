<script lang="ts">
	import type { Node, NodeProps } from '@xyflow/svelte';
	import SafeMedia from '$lib/components/SafeMedia.svelte';
	import { assetUrl } from '$lib/api';
	import { t } from '$lib/i18n.svelte';
	import NodeFrame from './NodeFrame.svelte';

	interface ArtifactNodeData extends Record<string, unknown> {
		canvasNodeId: number;
		title: string;
		/** Generated media file (image or video) — absolute path served via /api/file. */
		artifactPath: string | null;
		kind: 'image' | 'video';
		status: string;
		prompt?: string;
		/** Workflow that can render this card again. Null disables Regenerate. */
		workflowId?: number | null;
		sizeLabel?: string | null;
		onPreview?: () => void;
		onDuplicate?: () => void;
		onDelete?: () => void;
	}

	type ArtifactNode = Node<ArtifactNodeData, 'image' | 'video'>;

	let { data, selected }: NodeProps<ArtifactNode> = $props();

	const mediaSrc = $derived(data.artifactPath ? assetUrl(data.artifactPath) : null);
	// '#t=0.1' fragment paints the first frame (same trick as ClipMonitor).
	const videoSrc = $derived(data.kind === 'video' && mediaSrc ? mediaSrc + '#t=0.1' : null);
</script>

<NodeFrame
	nodeId={data.canvasNodeId}
	title={data.title}
	kind={data.kind}
	kindLabel={data.kind}
	status={data.status}
	sizeLabel={data.sizeLabel ?? null}
	{selected}
	sourceHandleId="asset"
	targetHandleId="in"
	onOpen={() => data.onPreview?.()}
	onDuplicate={data.onDuplicate}
	onDelete={data.onDelete}
>
	<div class="artifact-media">
		{#if videoSrc}
			<video class="media-el" src={videoSrc} muted playsinline preload="metadata"></video>
		{:else if mediaSrc}
			<SafeMedia class="media-el" src={mediaSrc} alt={data.title} kind="image" controls={false} />
		{:else if data.status === 'running' || data.status === 'pending'}
			<span class="placeholder">{t('canvas.generating')}</span>
		{:else}
			<span class="placeholder">{t('canvas.noMedia')}</span>
		{/if}
	</div>
</NodeFrame>

<style>
	.artifact-media {
		height: 124px;
		background: var(--bg-elevated);
		display: flex;
		align-items: center;
		justify-content: center;
		overflow: hidden;
	}
	.artifact-media :global(.media-el),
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
