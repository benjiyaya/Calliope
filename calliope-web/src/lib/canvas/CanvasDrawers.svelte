<script lang="ts">
	/**
	 * Floating drawer next to the tool rail: Node list, Asset library, Add node
	 * and Tools panels. Closes on Esc (handled by the workspace) or outside click.
	 */
	import { assetUrl } from '$lib/api';
	import type { WorkflowOption } from '$lib/agentComposer';
	import { t } from '$lib/i18n.svelte';
	import type { DrawerId } from './CanvasToolRail.svelte';

	export interface DrawerAsset {
		id: string;
		label: string;
		sub: string;
		path: string | null;
		kind: 'image' | 'video' | 'audio';
	}

	export interface DrawerNode {
		id: number;
		title: string;
		type: 'entity' | 'image' | 'video' | 'workflow' | 'stage' | 'text';
		entityType?: string | null;
		status?: string;
	}

	interface Props {
		drawer: DrawerId | null;
		nodes: DrawerNode[];
		assets: DrawerAsset[];
		workflows: WorkflowOption[];
		minimap: boolean;
		onClose: () => void;
		onFocusNode: (nodeId: number) => void;
		onSpawnAsset: (asset: DrawerAsset) => void;
		onAddWorkflow: (workflowId: number) => void;
		onAddStage: () => void;
		onTidy: () => void;
		onFit: () => void;
		onToggleMinimap: () => void;
	}

	let {
		drawer,
		nodes,
		assets,
		workflows,
		minimap,
		onClose,
		onFocusNode,
		onSpawnAsset,
		onAddWorkflow,
		onAddStage,
		onTidy,
		onFit,
		onToggleMinimap,
	}: Props = $props();

	let search = $state('');
	let typeFilter = $state<'all' | 'entity' | 'artifact' | 'workflow'>('all');

	$effect(() => {
		void drawer;
		search = '';
		typeFilter = 'all';
	});

	const NODE_FILTERS: Array<[typeof typeFilter, string]> = [
		['all', 'canvas.drawer.all'],
		['entity', 'canvas.drawer.entities'],
		['artifact', 'canvas.drawer.artifacts'],
		['workflow', 'canvas.drawer.workflows'],
	];

	const filteredNodes = $derived.by(() => {
		const q = search.trim().toLowerCase();
		return nodes.filter((n) => {
			if (typeFilter === 'entity' && !(n.type === 'entity' || n.type === 'stage')) return false;
			if (typeFilter === 'artifact' && !(n.type === 'image' || n.type === 'video')) return false;
			if (typeFilter === 'workflow' && n.type !== 'workflow') return false;
			return !q || n.title.toLowerCase().includes(q);
		});
	});
	const filteredAssets = $derived.by(() => {
		const q = search.trim().toLowerCase();
		return !q ? assets : assets.filter((a) => a.label.toLowerCase().includes(q) || a.sub.toLowerCase().includes(q));
	});
	const filteredWorkflows = $derived.by(() => {
		const q = search.trim().toLowerCase();
		return !q ? workflows : workflows.filter((w) => w.name.toLowerCase().includes(q));
	});
</script>

{#if drawer}
	<aside class="cv-drawer" data-testid="canvas-drawer" data-drawer={drawer}>
		<header class="cv-drawer-head">
			<span>{t(`canvas.drawer.${drawer}`)}</span>
			<button type="button" class="cv-drawer-close" aria-label={t('canvas.closeDock')} onclick={onClose}>×</button>
		</header>

		{#if drawer === 'nodes'}
			<input class="cv-drawer-search" placeholder={t('canvas.drawer.searchNodes')} bind:value={search} />
			<div class="cv-chips">
				{#each NODE_FILTERS as entry (entry[0])}
					<button type="button" class:active={typeFilter === entry[0]} onclick={() => (typeFilter = entry[0])}>
						{t(entry[1])}
					</button>
				{/each}
			</div>
			<div class="cv-drawer-list">
				{#each filteredNodes as node (node.id)}
					<button type="button" class="cv-drawer-item" data-testid={`drawer-node-${node.id}`} onclick={() => onFocusNode(node.id)}>
						<span class="cv-drawer-kind">{node.entityType ?? node.type}</span>
						<span class="cv-drawer-label">{node.title}</span>
					</button>
				{:else}
					<span class="cv-drawer-empty">{t('canvas.drawer.noNodes')}</span>
				{/each}
			</div>
		{:else if drawer === 'assets'}
			<input class="cv-drawer-search" placeholder={t('canvas.drawer.searchAssets')} bind:value={search} />
			<div class="cv-drawer-list">
				{#each filteredAssets as asset (asset.id)}
					<button
						type="button"
						class="cv-drawer-item asset"
						data-testid={`drawer-asset-${asset.id}`}
						title={t('canvas.drawer.spawnAsset')}
						onclick={() => onSpawnAsset(asset)}
					>
						<span class="cv-asset-thumb">
							{#if asset.kind === 'image' && asset.path}
								<img src={assetUrl(asset.path)} alt={asset.label} />
							{:else}
								<span>{asset.kind === 'video' ? '▶' : asset.kind === 'audio' ? '♪' : '▣'}</span>
							{/if}
						</span>
						<span class="cv-drawer-label">{asset.label}</span>
						<span class="cv-drawer-kind">{asset.sub}</span>
					</button>
				{:else}
					<span class="cv-drawer-empty">{t('canvas.drawer.noAssets')}</span>
				{/each}
			</div>
		{:else if drawer === 'add'}
			<input class="cv-drawer-search" placeholder={t('canvas.menu.searchWorkflows')} bind:value={search} />
			<div class="cv-drawer-list">
				{#each filteredWorkflows as wf (wf.id)}
					<button type="button" class="cv-drawer-item" data-testid={`drawer-add-workflow-${wf.id}`} onclick={() => onAddWorkflow(wf.id)}>
						<span class="cv-drawer-kind">{wf.kind}</span>
						<span class="cv-drawer-label">{wf.name}</span>
					</button>
				{:else}
					<span class="cv-drawer-empty">{t('canvas.menu.noWorkflows')}</span>
				{/each}
			</div>
			<button type="button" class="cv-drawer-action" data-testid="drawer-add-stage" onclick={onAddStage}>
				+ {t('canvas.addStage')}
			</button>
		{:else if drawer === 'tools'}
			<div class="cv-drawer-list">
				<button type="button" class="cv-drawer-item" data-testid="drawer-tool-tidy" onclick={onTidy}>
					<span class="cv-drawer-kind">▦</span>
					<span class="cv-drawer-label">{t('canvas.menu.autoLayout')}</span>
				</button>
				<button type="button" class="cv-drawer-item" onclick={onFit}>
					<span class="cv-drawer-kind">⤢</span>
					<span class="cv-drawer-label">{t('canvas.fitView')}</span>
				</button>
				<button type="button" class="cv-drawer-item" onclick={onToggleMinimap}>
					<span class="cv-drawer-kind">{minimap ? '◉' : '○'}</span>
					<span class="cv-drawer-label">{minimap ? t('canvas.hideMinimap') : t('canvas.showMinimap')}</span>
				</button>
			</div>
		{/if}
	</aside>
{/if}

<style>
	.cv-drawer {
		position: absolute;
		left: 72px;
		top: 12px;
		bottom: 70px;
		z-index: 22;
		width: 268px;
		display: flex;
		flex-direction: column;
		gap: 8px;
		padding: 10px;
		background: color-mix(in srgb, var(--bg-elevated) 96%, transparent);
		border: 1px solid var(--border);
		border-radius: 14px;
		box-shadow: 0 18px 48px rgba(0, 0, 0, 0.45);
		color: var(--text-primary);
		font-size: 12px;
	}
	.cv-drawer-head {
		display: flex;
		align-items: center;
		justify-content: space-between;
		font-size: 12.5px;
		font-weight: 650;
	}
	.cv-drawer-close {
		width: 22px;
		height: 22px;
		border: 0;
		border-radius: 6px;
		background: transparent;
		color: var(--text-secondary);
		cursor: pointer;
		font-size: 14px;
	}
	.cv-drawer-close:hover {
		background: var(--bg-surface);
		color: var(--text-primary);
	}
	.cv-drawer-search {
		height: 30px;
		padding: 0 9px;
		border: 1px solid var(--border);
		border-radius: 8px;
		background: var(--bg-surface);
		color: var(--text-primary);
		font: inherit;
		font-size: 12px;
		outline: none;
	}
	.cv-drawer-search:focus {
		border-color: var(--accent);
	}
	.cv-chips {
		display: flex;
		flex-wrap: wrap;
		gap: 4px;
	}
	.cv-chips button {
		height: 22px;
		padding: 0 8px;
		border-radius: 999px;
		border: 1px solid var(--border);
		background: transparent;
		color: var(--text-secondary);
		font: inherit;
		font-size: 10.5px;
		cursor: pointer;
	}
	.cv-chips button.active {
		background: color-mix(in srgb, var(--accent) 30%, var(--bg-surface));
		color: var(--text-primary);
	}
	.cv-drawer-list {
		flex: 1;
		min-height: 0;
		overflow-y: auto;
		display: flex;
		flex-direction: column;
		gap: 2px;
	}
	.cv-drawer-item {
		display: flex;
		align-items: center;
		gap: 7px;
		min-height: 30px;
		padding: 3px 6px;
		border: 0;
		border-radius: 7px;
		background: transparent;
		color: var(--text-primary);
		font: inherit;
		font-size: 12px;
		text-align: left;
		cursor: pointer;
	}
	.cv-drawer-item:hover {
		background: var(--bg-surface);
	}
	.cv-drawer-kind {
		font-size: 9px;
		letter-spacing: 0.05em;
		text-transform: uppercase;
		color: var(--text-muted);
		flex-shrink: 0;
	}
	.cv-drawer-label {
		flex: 1;
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.cv-asset-thumb {
		width: 26px;
		height: 26px;
		border-radius: 6px;
		overflow: hidden;
		background: var(--bg-surface);
		border: 1px solid var(--border);
		display: inline-flex;
		align-items: center;
		justify-content: center;
		color: var(--text-secondary);
		flex-shrink: 0;
	}
	.cv-asset-thumb img {
		width: 100%;
		height: 100%;
		object-fit: cover;
		display: block;
	}
	.cv-drawer-empty {
		font-size: 11px;
		color: var(--text-muted);
		padding: 6px;
	}
	.cv-drawer-action {
		height: 30px;
		border-radius: 8px;
		border: 1px dashed var(--border);
		background: transparent;
		color: var(--text-secondary);
		font: inherit;
		font-size: 12px;
		font-weight: 600;
		cursor: pointer;
	}
	.cv-drawer-action:hover {
		color: var(--text-primary);
		border-color: var(--accent);
	}
</style>
