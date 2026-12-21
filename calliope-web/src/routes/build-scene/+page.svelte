<script lang="ts">
	import { onMount } from 'svelte';
	import { toStore } from 'svelte/store';
	import { createMutation, createQuery, useQueryClient } from '@tanstack/svelte-query';
	import { page } from '$app/state';
	import AppHeader from '$lib/components/AppHeader.svelte';
	import AgentChat from '$lib/components/agent/AgentChat.svelte';
	import AgentComposer from '$lib/components/agent/AgentComposer.svelte';
	import { agentApi, workflows, type AgentSession } from '$lib/api';
	import type { AgentComposerPayload, SkillOption, WorkflowOption } from '$lib/agentComposer';
	import { AgentSessionRuntime } from '$lib/agent/agentSession.svelte';
	import { connectEvents } from '$lib/events';
	import { toast } from '$lib/toast';
	import { t } from '$lib/i18n.svelte';
	import { stageStore } from '$lib/stage/stageStore.svelte';
	import { stageApi } from '$lib/stage/api';
	import DirectorDesk from '$lib/stage/components/DirectorDesk.svelte';
	import StageSessionRail from '$lib/stage/components/StageSessionRail.svelte';

	const client = useQueryClient();

	// ---- multi-session: one stage per session, rail-switchable -------------
	// The rail lists sandbox sessions born in the Director Desk (`origin`
	// 'scene'). Selection persists in localStorage; deleting a session removes
	// its composition first (the FK alone would orphan it).

	const ACTIVE_SESSION_KEY = 'calliope.shot.activeSession';
	const RAIL_KEY = 'calliope.shot.railCollapsed';
	const CHAT_KEY = 'calliope.shot.chatCollapsed';

	const queryCompositionId = (() => {
		const raw = page.url.searchParams.get('composition');
		const n = Number(raw ?? '');
		return Number.isFinite(n) && n > 0 ? n : null;
	})();
	const requestedActionRaw = page.url.searchParams.get('action');
	const requestedAction: 'sync' | 'record' | null =
		requestedActionRaw === 'sync' || requestedActionRaw === 'record' ? requestedActionRaw : null;

	let sessionId = $state<number | null>(null);
	let compositionReady = $state(false);
	let switching = $state(false);
	let railCollapsed = $state(false);
	let chatCollapsed = $state(false);
	let canvasBackHref = $state<string | null>(null);

	$effect(() => {
		railCollapsed = localStorage.getItem(RAIL_KEY) === '1';
		chatCollapsed = localStorage.getItem(CHAT_KEY) === '1';
	});

	function toggleRail() {
		railCollapsed = !railCollapsed;
		localStorage.setItem(RAIL_KEY, railCollapsed ? '1' : '0');
	}

	function toggleChat() {
		chatCollapsed = !chatCollapsed;
		localStorage.setItem(CHAT_KEY, chatCollapsed ? '1' : '0');
	}

	function isSceneSession(s: AgentSession): boolean {
		return s.project_id == null && s.origin === 'scene';
	}

	async function refreshCaptures() {
		if (stageStore.compositionId == null) return;
		await stageStore.refreshCaptures();
	}

	async function renameDefaultComposition(session: number, compId: number, title: string) {
		await agentApi.patchSession(session, { title });
		await fetch(`/api/shots/${compId}`, {
			method: 'PATCH',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify({ title }),
		});
		if (stageStore.compositionId === compId) stageStore.title = title;
	}

	async function activateSession(id: number, { persist = true } = {}) {
		if (switching) return;
		switching = true;
		try {
			if (stageStore.compositionId != null) await stageStore.flushSave();
			sessionId = id;
			compositionReady = false;
			if (persist) localStorage.setItem(ACTIVE_SESSION_KEY, String(id));
			const comp = await stageStore.loadBySession(id);
			if (comp && comp.title === 'Untitled composition') {
				await renameDefaultComposition(id, comp.id, `Scene · ${id}`);
			}
			await refreshCaptures();
			compositionReady = true;
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('buildScene.openCompositionFailed'));
			compositionReady = true;
		} finally {
			switching = false;
		}
	}

	async function activateCanvasComposition(compositionId: number, action: 'sync' | 'record' | null) {
		try {
			compositionReady = false;
			const comp = await stageStore.loadById(compositionId);
			sessionId = comp.agent_session_id ?? null;
			if (comp.canvas_id != null) canvasBackHref = `/canvas/${comp.canvas_id}`;
			await refreshCaptures();
			compositionReady = true;
			if (action) pendingAction = action;
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('buildScene.openCompositionFailed'));
			compositionReady = true;
		}
	}

	let pendingAction = $state<'sync' | 'record' | null>(requestedAction);

	$effect(() => {
		if (compositionReady || queryCompositionId != null) return;
		void (async () => {
			try {
				// origin=scene: this page's own rail entries. The default list
				// (AI Canvas) excludes them, so the two surfaces never leak.
				const sessions = await agentApi.listSceneSessions();
				const stored = Number(localStorage.getItem(ACTIVE_SESSION_KEY) ?? '');
				const sceneSessions = sessions.filter(isSceneSession);
				const initial = sceneSessions.find((s) => s.id === stored) ?? sceneSessions[0] ?? null;
				if (initial) {
					await activateSession(initial.id, { persist: false });
				} else {
					const session = await agentApi.createSession({ origin: 'scene' });
					await activateSession(session.id);
				}
				compositionReady = true;
			} catch (err) {
				toast.error(err instanceof Error ? err.message : t('buildScene.openCompositionFailed'));
				compositionReady = true;
			}
		})();
	});

	// Canvas "3D Stage" card → /build-scene?composition=<id>[&action=sync|record]
	$effect(() => {
		if (queryCompositionId == null || compositionReady) return;
		void activateCanvasComposition(queryCompositionId, requestedAction);
	});

	async function handleNewScene() {
		if (switching) return;
		try {
			const session = await agentApi.createSession({ origin: 'scene' });
			canvasBackHref = null;
			pendingAction = null;
			await activateSession(session.id);
			await client.invalidateQueries({ queryKey: ['agent-sessions', 'scene'] });
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('buildScene.createSceneFailed'));
		}
	}

	async function handleDeleteScene(id: number) {
		if (switching) return;
		try {
			// Delete the composition FIRST — agent_sessions FK would otherwise
			// orphan it (ON DELETE SET NULL) and its captures would linger.
			const comps = await stageApi.listCompositions();
			const mine = comps.find((c) => c.agent_session_id === id);
			if (mine) await stageApi.deleteComposition(mine.id);
			await agentApi.deleteSession(id);
			if (Number(localStorage.getItem(ACTIVE_SESSION_KEY)) === id) {
				localStorage.removeItem(ACTIVE_SESSION_KEY);
			}
			const sessions = await agentApi.listSceneSessions();
			const next = sessions.find(isSceneSession);
			await client.invalidateQueries({ queryKey: ['agent-sessions', 'scene'] });
			if (next && next.id !== sessionId) {
				await activateSession(next.id);
			} else if (!next) {
				await handleNewScene();
			}
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('buildScene.deleteSceneFailed'));
		}
	}

	// ---- chat (the shared AgentSessionRuntime; stage.* events handled below) --

	const STAGE_TOOLS = new Set([
		'get_stage',
		'list_stage_presets',
		'build_stage_from_prompt',
		'add_actor',
		'update_actor',
		'remove_actor',
		'apply_formation',
		'add_prop',
		'update_prop',
		'remove_prop',
		'add_camera',
		'update_camera',
		'remove_camera',
		'set_active_camera',
		'set_camera_move',
		'set_lighting',
		'set_environment',
		'add_keyframe',
		'update_keyframe',
		'delete_keyframe',
		'move_keyframe_time',
		'set_playback',
		'clear_motion',
		'request_capture',
		'record_build_scene_gate',
		'get_build_scene_gates',
	]);

	const agentRuntime = new AgentSessionRuntime({
		sessionsKey: () => ['agent-sessions', 'scene'],
		activeId: () => sessionId,
		onToolFinish: (name) => {
			// A stage tool finished server-side: refetch promptly so the
			// viewport follows even before shot.updated SSE lands.
			if (STAGE_TOOLS.has(name)) {
				void stageStore.handleShotUpdated({
					shot_id: stageStore.compositionId ?? undefined,
					reason: 'tool',
				});
			}
		},
	});
	let composerDraft = $state('');
	let composerNonce = $state(0);

	const sessionQuery = createQuery(
		toStore(() => ({
			queryKey: ['agent-session', sessionId],
			queryFn: () => agentApi.getSession(sessionId!),
			enabled: sessionId != null,
		})),
	);
	const messages = $derived($sessionQuery.data?.messages ?? []);
	const sessionsQuery = createQuery({
		queryKey: ['agent-sessions', 'scene'],
		queryFn: agentApi.listSceneSessions,
	});
	const sessions = $derived($sessionsQuery.data ?? []);
	const activeSession = $derived(
		sessionId != null ? (sessions.find((s) => s.id === sessionId) ?? null) : null,
	);
	const running = $derived(Boolean(activeSession?.running || activeSession?.status === 'running'));

	const skillsQuery = createQuery({
		queryKey: ['agent-skills'],
		queryFn: agentApi.listSkills,
	});
	const skillOptions = $derived<SkillOption[]>($skillsQuery.data ?? []);

	const workflowsQuery = createQuery({
		queryKey: ['workflows'],
		queryFn: workflows.list,
	});
	const composerWorkflows = $derived<WorkflowOption[]>(
		($workflowsQuery.data ?? [])
			.filter((w) => w.is_enabled)
			.map((w) => ({
				id: w.id,
				name: w.name,
				kind: w.kind,
				description: w.description,
				is_enabled: w.is_enabled,
			})),
	);

	const SHOT_SUGGESTIONS = [
		{ labelKey: 'buildScene.suggestionTwoPerson', prompt: 'Build a rainy cyber street at night with two actors facing each other in a low-angle standoff.' },
		{ labelKey: 'buildScene.suggestionHeroPose', prompt: 'Add an actor in an action pose with a low-angle close-up camera pin.' },
		{ labelKey: 'buildScene.suggestionBlockout', prompt: 'Build a studio interior with a desk, two chairs and two actors sitting across from each other.' },
		{ labelKey: 'buildScene.suggestionCapture', prompt: 'Frame a medium close-up on Cam 2 and capture a reference image.' },
	];
	const suggestionOptions = $derived(
		SHOT_SUGGESTIONS.map((s) => ({ label: t(s.labelKey), prompt: s.prompt })),
	);

	const sendMutation = createMutation({
		mutationFn: (payload: AgentComposerPayload) => agentApi.postMessage(sessionId!, payload),
		onMutate: () => {
			const s = sessions.find((x) => x.id === sessionId);
			const steering = Boolean(s?.running || s?.status === 'running');
			if (!steering) {
				agentRuntime.resetStream();
			}
		},
		onSuccess: async () => {
			await client.invalidateQueries({ queryKey: ['agent-session', sessionId] });
			await client.invalidateQueries({ queryKey: ['agent-sessions', 'scene'] });
		},
		onError: (err) => {
			toast.error(err instanceof Error ? err.message : t('buildScene.sendFailed'));
		},
	});

	async function handleSend(payload: AgentComposerPayload) {
		if (sessionId == null) {
			toast.error(t('buildScene.stillLoading'));
			return;
		}
		$sendMutation.mutate(payload);
	}

	function handleQuestionAnswer(option: string, _scope: string, questionSeq: number) {
		if (running || sessionId == null) return;
		handleSend({ content: option, mentions: [], attachments: [], answer_to: questionSeq });
	}

	async function cancelRun() {
		if (sessionId == null) return;
		try {
			await agentApi.cancel(sessionId);
			await client.invalidateQueries({ queryKey: ['agent-sessions', 'scene'] });
			await client.invalidateQueries({ queryKey: ['agent-session', sessionId] });
			toast.info(t('buildScene.runCancelled'));
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('buildScene.cancelFailed'));
		}
	}

	/** Prompt bar "Ask agent": send the text to the chat (steering if a turn runs). */
	function handleAskAgent(text: string) {
		if (sessionId == null) {
			toast.info(t('stage.askUnavailable'));
			return;
		}
		chatCollapsed = false;
		localStorage.setItem(CHAT_KEY, '0');
		handleSend({ content: text, mentions: [], attachments: [] });
	}

	onMount(() => {
		const stop = connectEvents((ev) => {
			if (ev.type === 'events.resync') {
				client.invalidateQueries({ queryKey: ['agent-sessions', 'scene'] });
				if (sessionId != null) client.invalidateQueries({ queryKey: ['agent-session', sessionId] });
				void refreshCaptures();
				return;
			}
			switch (ev.type) {
				case 'shot.updated':
					void stageStore.handleShotUpdated(ev.data as { shot_id?: number; reason?: string });
					break;
				case 'shot.capture.saved': {
					const data = ev.data as { shot_id?: number };
					if (data.shot_id === stageStore.compositionId) void refreshCaptures();
					break;
				}
				case 'agent.session.updated':
				case 'agent.message':
				case 'agent.token':
				case 'agent.thinking':
				case 'agent.tool':
				case 'agent.plan':
				case 'agent.task':
					agentRuntime.handleAgentEvent(ev);
					break;
			}
		});
		return stop;
	});
</script>

<div class="shell">
	<AppHeader active="build-scene" />

	<div class="workspace">
		<StageSessionRail
			{sessions}
			activeId={sessionId}
			onSelect={(id) => void activateSession(id)}
			onNew={() => void handleNewScene()}
			onDelete={(id) => void handleDeleteScene(id)}
			collapsed={railCollapsed}
			onToggleCollapse={toggleRail}
		/>

		<main class="center-panel">
			{#if compositionReady}
				<DirectorDesk store={stageStore} onask={handleAskAgent} initialAction={pendingAction} backHref={canvasBackHref} />
			{:else}
				<div class="loading">{t('buildScene.preparing')}</div>
			{/if}
		</main>

		{#if sessionId != null}
			<aside class="chat-panel" class:collapsed={chatCollapsed}>
				<header class="chat-head">
					{#if chatCollapsed}
						<span class="chat-title-vert">{t('buildScene.title')}</span>
					{:else}
						<span class="chat-title">{activeSession?.title ?? t('buildScene.title')}</span>
						<span class="badge">{t('buildScene.builderBadge')}</span>
					{/if}
					<button
						class="chat-toggle"
						onclick={toggleChat}
						title={chatCollapsed ? t('buildScene.expandChat') : t('buildScene.collapseChat')}
						aria-expanded={!chatCollapsed}
					>
						{chatCollapsed ? '‹' : '›'}
					</button>
				</header>
				{#if !chatCollapsed}
					<AgentChat
						{messages}
						liveTools={agentRuntime.liveTools}
						streaming={agentRuntime.streaming}
						streamingReasoning={agentRuntime.streamingReasoning}
						jobs={[]}
						{running}
						loading={sessionId != null && $sessionQuery.isLoading}
						suggestions={suggestionOptions}
						onSuggestion={(text) => {
							composerDraft = text;
							composerNonce++;
						}}
						onAnswer={handleQuestionAnswer}
						{sessionId}
					/>
					<AgentComposer
						{running}
						draft={composerDraft}
						draftNonce={composerNonce}
						workflows={composerWorkflows}
						skills={skillOptions}
						onSend={handleSend}
						onCancel={cancelRun}
					/>
				{/if}
			</aside>
		{/if}
	</div>
</div>

<style>
	.shell {
		display: flex;
		flex-direction: column;
		height: 100vh;
		overflow: hidden;
	}
	.workspace {
		flex: 1;
		display: flex;
		min-height: 0;
		position: relative;
	}
	.center-panel {
		flex: 1;
		min-width: 0;
		display: flex;
		flex-direction: column;
		min-height: 0;
	}
	.loading {
		flex: 1;
		display: grid;
		place-items: center;
		opacity: 0.5;
		font-size: 13px;
	}
	.chat-panel {
		width: 360px;
		flex-shrink: 0;
		border-left: 1px solid var(--border, #232733);
		display: flex;
		flex-direction: column;
		min-height: 0;
		transition: width 0.18s ease;
	}
	.chat-panel.collapsed {
		width: 40px;
	}
	.chat-panel.collapsed .chat-head {
		flex-direction: column;
		align-items: center;
		padding: 10px 4px;
		gap: 8px;
		border-bottom: none;
	}
	.chat-title-vert {
		writing-mode: vertical-rl;
		font-size: 12px;
		font-weight: 600;
		opacity: 0.75;
		letter-spacing: 0.04em;
	}
	.chat-toggle {
		border: 1px solid var(--border, #2a2f3a);
		background: transparent;
		color: inherit;
		border-radius: 6px;
		width: 22px;
		height: 22px;
		display: flex;
		align-items: center;
		justify-content: center;
		cursor: pointer;
		font-size: 13px;
		flex-shrink: 0;
	}
	.chat-toggle:hover {
		background: rgba(255, 255, 255, 0.08);
	}
	.chat-head {
		display: flex;
		align-items: center;
		gap: 8px;
		padding: 10px 14px;
		border-bottom: 1px solid var(--border, #232733);
	}
	.chat-head .chat-toggle {
		margin-left: auto;
	}
	.chat-panel.collapsed .chat-head .chat-toggle {
		margin-left: 0;
	}
	.chat-title {
		font-size: 13px;
		font-weight: 600;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.badge {
		margin-left: auto;
		font-size: 10px;
		text-transform: uppercase;
		letter-spacing: 0.06em;
		border: 1px solid var(--border, #2a2f3a);
		border-radius: 999px;
		padding: 2px 8px;
		opacity: 0.7;
	}
</style>
