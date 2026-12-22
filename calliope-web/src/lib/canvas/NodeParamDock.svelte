<script lang="ts">
	/**
	 * Floating parameter dock for a single selected card — replaces the old
	 * in-card NodeComposer and the page-level generation-review modal. Shows
	 * the prompt, wired references and roles, and the actions for that node:
	 * Generate (manual workflow run), Regenerate (artifact / clip), Send to agent.
	 * Placement: below the anchor card, flipping above → beside → clamped.
	 */
	import { t } from '$lib/i18n.svelte';
	import type { MediaRef } from './graph.svelte';
	import { placeFloating } from './layout';

	export interface DockNode {
		canvasNodeId: number;
		title: string;
		nodeType: 'entity' | 'image' | 'video' | 'workflow' | 'stage';
		entityType?: string | null;
		prompt: string;
		workflowId: number | null;
		references: MediaRef[];
		roles?: string[];
		status?: string;
		busy?: boolean;
		hasMedia?: boolean;
	}

	interface Props {
		node: DockNode | null;
		anchor: { x: number; y: number; w: number; h: number } | null;
		viewport: { w: number; h: number };
		onClose: () => void;
		onGenerate: (node: DockNode, prompt: string) => void;
		onRegenerate: (node: DockNode, prompt: string) => void;
		onSendToAgent: (prompt: string) => void;
		onPreview?: (node: DockNode) => void;
	}

	let {
		node,
		anchor,
		viewport,
		onClose,
		onGenerate,
		onRegenerate,
		onSendToAgent,
		onPreview,
	}: Props = $props();

	let draft = $state('');
	let draftFor = -1;

	$effect(() => {
		if (!node) {
			draftFor = -1;
			return;
		}
		if (node.canvasNodeId !== draftFor) {
			draftFor = node.canvasNodeId;
			draft = node.prompt ?? '';
		}
	});

	const placement = $derived(anchor ? placeFloating(anchor, { w: 384, h: 264 }, viewport, 14) : null);
	const canGenerate = $derived(node?.nodeType === 'workflow');
	const canRegenerate = $derived(
		Boolean(
			node &&
				node.workflowId != null &&
				(node.nodeType === 'image' ||
					node.nodeType === 'video' ||
					node.entityType === 'clip' ||
					node.entityType === 'scene'),
		),
	);
</script>

{#if node && placement}
	<div
		class="cv-dock"
		style={`left:${placement.x}px;top:${placement.y}px`}
		data-testid="node-param-dock"
		data-side={placement.side}
		role="dialog"
		aria-label={t('canvas.paramDock')}
	>
		<header class="cv-dock-head">
			<span class="cv-dock-kind">{node.entityType ?? node.nodeType}</span>
			<span class="cv-dock-title" title={node.title}>{node.title}</span>
			{#if onPreview && node.hasMedia}
				<button
					type="button"
					class="cv-dock-icon"
					title={t('canvas.expandPreview')}
					aria-label={t('canvas.expandPreview')}
					onclick={() => onPreview(node)}>⤢</button
				>
			{/if}
			<button
				type="button"
				class="cv-dock-icon"
				title={t('canvas.closeDock')}
				aria-label={t('canvas.closeDock')}
				onclick={onClose}>×</button
			>
		</header>

		{#if node.roles && node.roles.length > 0}
			<div class="cv-dock-roles">
				{#each node.roles as role (role)}
					<span class="cv-role-chip">{role}</span>
				{/each}
			</div>
		{/if}

		<textarea
			class="cv-dock-prompt"
			rows="4"
			data-testid="dock-prompt"
			placeholder={t('canvas.promptPlaceholder')}
			bind:value={draft}
		></textarea>

		{#if node.references.length > 0}
			<div class="cv-dock-refs" aria-label={t('canvas.references')}>
				{#each node.references as ref (`${ref.kind}-${ref.url}`)}
					<span class="cv-ref" title={ref.name}>
						{#if ref.kind === 'image'}
							<img src={ref.url} alt={ref.name} />
						{:else if ref.kind === 'video'}
							<span class="cv-ref-kind">▶</span>
						{:else}
							<span class="cv-ref-kind">♪</span>
						{/if}
					</span>
				{/each}
			</div>
		{/if}

		<footer class="cv-dock-foot">
			<button
				type="button"
				class="cv-btn"
				data-testid="dock-send-agent"
				onclick={() => onSendToAgent(draft.trim() || node.prompt || node.title)}
			>
				{t('canvas.sendToAgent')}
			</button>
			{#if canGenerate}
				<button
					type="button"
					class="cv-btn primary"
					data-testid="dock-generate"
					disabled={node.busy || node.status === 'running'}
					onclick={() => onGenerate(node, draft.trim())}
				>
					{node.busy || node.status === 'running' ? t('canvas.running') : t('canvas.generate')}
				</button>
			{/if}
			{#if canRegenerate}
				<button
					type="button"
					class="cv-btn primary"
					data-testid="dock-regenerate"
					disabled={!draft.trim()}
					onclick={() => onRegenerate(node, draft.trim())}
				>
					{t('canvas.regenerate')}
				</button>
			{/if}
		</footer>
	</div>
{/if}

<style>
	.cv-dock {
		position: absolute;
		z-index: 30;
		width: 384px;
		max-width: calc(100% - 16px);
		display: flex;
		flex-direction: column;
		gap: 8px;
		padding: 10px;
		background: var(--bg-elevated);
		border: 1px solid color-mix(in srgb, var(--accent) 45%, var(--border));
		border-radius: 12px;
		box-shadow: 0 18px 50px rgba(0, 0, 0, 0.45);
	}
	.cv-dock-head {
		display: flex;
		align-items: center;
		gap: 6px;
		min-width: 0;
	}
	.cv-dock-kind {
		font-size: 9px;
		letter-spacing: 0.06em;
		text-transform: uppercase;
		color: var(--text-secondary);
		border: 1px solid var(--border);
		border-radius: 999px;
		padding: 1px 6px;
		flex-shrink: 0;
	}
	.cv-dock-title {
		flex: 1;
		min-width: 0;
		font-size: 12px;
		font-weight: 600;
		color: var(--text-primary);
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.cv-dock-icon {
		width: 22px;
		height: 22px;
		border: 0;
		border-radius: 6px;
		background: transparent;
		color: var(--text-secondary);
		cursor: pointer;
		font-size: 13px;
		line-height: 1;
		flex-shrink: 0;
	}
	.cv-dock-icon:hover {
		background: var(--bg-surface);
		color: var(--text-primary);
	}
	.cv-dock-roles {
		display: flex;
		flex-wrap: wrap;
		gap: 4px;
	}
	.cv-role-chip {
		font-size: 9.5px;
		color: var(--text-secondary);
		background: var(--bg-surface);
		border: 1px solid var(--border);
		border-radius: 999px;
		padding: 1px 7px;
	}
	.cv-dock-prompt {
		width: 100%;
		box-sizing: border-box;
		resize: vertical;
		min-height: 64px;
		border: 1px solid var(--border);
		border-radius: 8px;
		background: var(--bg-surface);
		color: var(--text-primary);
		font: inherit;
		font-size: 12.5px;
		line-height: 1.45;
		padding: 7px 9px;
	}
	.cv-dock-prompt:focus {
		outline: none;
		border-color: var(--accent);
	}
	.cv-dock-refs {
		display: flex;
		flex-wrap: wrap;
		gap: 5px;
	}
	.cv-ref {
		width: 34px;
		height: 34px;
		border-radius: 6px;
		overflow: hidden;
		background: var(--bg-surface);
		border: 1px solid var(--border);
		display: inline-flex;
		align-items: center;
		justify-content: center;
		flex-shrink: 0;
	}
	.cv-ref img {
		width: 100%;
		height: 100%;
		object-fit: cover;
		display: block;
	}
	.cv-ref-kind {
		font-size: 12px;
		color: var(--text-secondary);
	}
	.cv-dock-foot {
		display: flex;
		justify-content: flex-end;
		gap: 6px;
	}
	.cv-btn {
		height: 28px;
		padding: 0 10px;
		border-radius: 8px;
		border: 1px solid var(--border);
		background: transparent;
		color: var(--text-primary);
		font: inherit;
		font-size: 12px;
		font-weight: 600;
		cursor: pointer;
		white-space: nowrap;
	}
	.cv-btn:hover:not(:disabled) {
		background: var(--bg-surface);
	}
	.cv-btn:disabled {
		opacity: 0.5;
		cursor: default;
	}
	.cv-btn.primary {
		background: var(--accent);
		border-color: transparent;
		color: #fff;
	}
	.cv-btn.primary:hover:not(:disabled) {
		background: var(--accent-hover, var(--accent));
	}
</style>
