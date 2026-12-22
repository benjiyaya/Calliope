<script lang="ts">
	/**
	 * AI Canvas page (v2.2 — refreshed chrome). This file keeps the session +
	 * chat wiring, queries and SSE handling; the flow stage (graph sync, node
	 * cards, dock, menus, drawer, shortcuts) lives in
	 * `$lib/canvas/CanvasWorkspace.svelte` (+ `graph.svelte.ts`, `layout.ts`).
	 */
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { toStore } from 'svelte/store';
	import { createMutation, createQuery, useQueryClient } from '@tanstack/svelte-query';
	import '$lib/canvas/tokens.css';
	import AppHeader from '$lib/components/AppHeader.svelte';
	import AgentChat from '$lib/components/agent/AgentChat.svelte';
	import AgentComposer from '$lib/components/agent/AgentComposer.svelte';
	import AgentSessionSidebar from '$lib/components/agent/AgentSessionSidebar.svelte';
	import AgentPlanPanel from '$lib/components/agent/AgentPlanPanel.svelte';
	import CanvasWorkspace from '$lib/canvas/CanvasWorkspace.svelte';
	import Icon from '$lib/components/ui/Icon.svelte';
	import { t } from '$lib/i18n.svelte';
	import { storageGet, storageSet } from '$lib/storage';
	import {
		agentApi,
		canvasApi,
		jobsApi,
		playgroundApi,
		settings as settingsApi,
		workflows,
		type AgentMessage,
		type AgentPlan,
		type AgentSession,
	} from '$lib/api';
	import type { AgentComposerPayload, SkillOption, WorkflowOption } from '$lib/agentComposer';
	import { AgentSessionRuntime } from '$lib/agent/agentSession.svelte';
	import { createCoalescedInvalidator } from '$lib/queryCoalesce';
	import { connectEvents } from '$lib/events';
	import { toast } from '$lib/toast';

	const client = useQueryClient();

	const canvasId = Number(page.params.id);
	if (!Number.isFinite(canvasId)) {
		throw new Error(t('canvas.invalidId'));
	}

	const RAIL_KEY = 'calliope.canvas.railCollapsed';
	const CHAT_KEY = 'calliope.canvas.chatCollapsed';
	const SESSION_KEY = 'calliope.agents.activeSession';

	// ---- canvas query (shared with CanvasWorkspace via props) ---------------

	const canvasQuery = createQuery({
		queryKey: ['canvas', canvasId],
		queryFn: () => canvasApi.get(canvasId),
	});

	const canvas = $derived($canvasQuery.data?.canvas ?? null);
	const projectId = $derived(canvas?.project_id ?? null);
	let stageSignal = $state(0);

	// ---- sessions + chat ----------------------------------------------------

	let activeId = $state<number | null>(null);
	const invalidateLater = createCoalescedInvalidator(client);

	const agentRuntime = new AgentSessionRuntime({
		sessionsKey: () => ['agent-sessions'],
		activeId: () => activeId,
		onResetLive: () => {
			composerDraft = '';
			composerNonce = 0;
		},
		onToolFinish: (_name, result) => {
			invalidateLater(['canvas', canvasId]);
			invalidateLater(['canvas-scenes']);
			invalidateLater(['canvas-assets']);
			const linked = Number((result as { project_id?: number } | undefined)?.project_id);
			if (Number.isFinite(linked) && linked > 0 && activeId != null) {
				void followProject(linked, activeId);
			}
		},
	});
	let composerDraft = $state('');
	let composerNonce = $state(0);
	let sessionScopeHandled = $state(false);

	const sessionsQuery = createQuery({
		queryKey: ['agent-sessions'],
		queryFn: () => agentApi.listSessions(),
	});

	const sessions = $derived($sessionsQuery.data ?? []);
	const activeSession = $derived(
		activeId != null ? (sessions.find((s) => s.id === activeId) ?? null) : null,
	);
	const running = $derived(Boolean(activeSession?.running || activeSession?.status === 'running'));

	const sessionQuery = createQuery(
		toStore(() => ({
			queryKey: ['agent-session', activeId],
			queryFn: () => agentApi.getSession(activeId!),
			enabled: activeId != null,
		})),
	);
	const messages = $derived($sessionQuery.data?.messages ?? []);
	const plan = $derived(agentRuntime.livePlan ?? ($sessionQuery.data?.plan ?? null));

	const jobsQuery = createQuery(
		toStore(() => ({
			queryKey: ['agent-project-jobs', projectId ?? 'sandbox'],
			queryFn: () => (projectId != null ? jobsApi.list(projectId) : playgroundApi.jobs()),
			enabled: activeId != null,
		})),
	);
	const jobs = $derived($jobsQuery.data ?? []);

	const workflowsQuery = createQuery({
		queryKey: ['workflows'],
		queryFn: workflows.list,
	});
	const settingsQuery = createQuery({
		queryKey: ['settings'],
		queryFn: settingsApi.get,
	});
	const routerRowLabel = $derived(
		$settingsQuery.data?.comfy_api_key && $settingsQuery.data?.comfy_router_enabled
			? t('router.minimaxH3')
			: null,
	);
	const enabledWorkflows = $derived<WorkflowOption[]>(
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

	const skillsQuery = createQuery({
		queryKey: ['agent-skills'],
		queryFn: agentApi.listSkills,
	});
	const skillOptions = $derived<SkillOption[]>($skillsQuery.data ?? []);

	// Initial session: ?session= param → stored → scope-matching default.
	$effect(() => {
		if (sessionScopeHandled || sessions.length === 0 || canvas == null) return;
		sessionScopeHandled = true;
		const paramSession = page.url.searchParams.get('session');
		const pid = Number(paramSession);
		if (paramSession != null && Number.isFinite(pid) && pid > 0) {
			// Trust the deep-link param even when the (possibly cached) sessions
			// list doesn't contain it yet: /agents?project=&task= hands us a
			// session created milliseconds ago.
			activeId = pid;
			storageSet(SESSION_KEY, String(pid));
			const prefill = sessionStorage.getItem('calliope.canvas.composerPrefill');
			if (prefill) {
				sessionStorage.removeItem('calliope.canvas.composerPrefill');
				setComposerDraft(prefill);
			}
			replaceUrlParam('session');
			return;
		}
		const stored = Number(storageGet(SESSION_KEY));
		if (Number.isFinite(stored) && sessions.some((s) => s.id === stored)) {
			const s = sessions.find((x) => x.id === stored)!;
			if ((s.project_id ?? null) === (canvas.project_id ?? null)) {
				activeId = s.id;
				return;
			}
		}
		if (canvas.project_id != null) {
			const s = sessions.find((x) => x.project_id === canvas.project_id);
			activeId = s?.id ?? null;
		} else {
			const s = sessions.find((x) => x.project_id == null);
			activeId = s?.id ?? null;
		}
	});

	function replaceUrlParam(key: string) {
		const url = new URL(page.url);
		url.searchParams.delete(key);
		goto(url.pathname + (url.search || ''), {
			replaceState: true,
			keepFocus: true,
			noScroll: true,
		});
	}

	let followedProjectId: number | null = null;

	async function followProject(projectId: number, sessionId: number) {
		if (canvas?.project_id === projectId || followedProjectId === projectId) return;
		followedProjectId = projectId;
		try {
			const graph = await canvasApi.ensureForProject(projectId);
			await client.invalidateQueries({ queryKey: ['agent-sessions'] });
			if (graph.canvas.id === canvasId) {
				await client.invalidateQueries({ queryKey: ['canvas', canvasId] });
				await client.invalidateQueries({ queryKey: ['canvas-scenes'] });
				await client.invalidateQueries({ queryKey: ['canvas-assets'] });
				return;
			}
			goto(`/canvas/${graph.canvas.id}?session=${sessionId}`);
		} catch (err) {
			followedProjectId = null;
			toast.error(err instanceof Error ? err.message : t('canvas.openThatFailed'));
		}
	}

	$effect(() => {
		const pid = activeSession?.project_id ?? null;
		const sid = activeSession?.id ?? null;
		const canvasPid = canvas?.project_id ?? null;
		if (pid == null) return;
		if (sid == null || pid === canvasPid) return;
		void followProject(pid, sid);
	});

	async function selectSession(id: number) {
		const s = sessions.find((x) => x.id === id);
		if (!s || !canvas) return;
		storageSet(SESSION_KEY, String(id));
		const sameScope =
			(s.project_id ?? null) === (canvas.project_id ?? null) ||
			(canvas.project_id != null && s.project_id === canvas.project_id);
		if (sameScope) {
			activeId = id;
			agentRuntime.resetLiveViews();
			return;
		}
		try {
			const graph = s.project_id
				? await canvasApi.ensureForProject(s.project_id)
				: await canvasApi.ensureForSession(s.id);
			goto(`/canvas/${graph.canvas.id}?session=${s.id}`);
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('canvas.openThatFailed'));
		}
	}

	function setComposerDraft(text: string) {
		composerDraft = text;
		composerNonce++;
	}

	function seedEmptySession(s: AgentSession) {
		client.setQueryData(['agent-session', s.id], { ...s, messages: [], plan: null });
	}

	async function newSandbox() {
		agentRuntime.resetLiveViews();
		try {
			const s = await agentApi.createSession({});
			seedEmptySession(s);
			await client.invalidateQueries({ queryKey: ['agent-sessions'] });
			const graph = await canvasApi.ensureForSession(s.id);
			goto(`/canvas/${graph.canvas.id}?session=${s.id}`);
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('canvas.sessionCreateFailed'));
		}
	}

	async function newProjectChat(pid: number) {
		agentRuntime.resetLiveViews();
		try {
			const s = await agentApi.createSession({ project_id: pid });
			seedEmptySession(s);
			await client.invalidateQueries({ queryKey: ['agent-sessions'] });
			if (canvas?.project_id === pid) {
				activeId = s.id;
			} else {
				const graph = await canvasApi.ensureForProject(pid);
				goto(`/canvas/${graph.canvas.id}?session=${s.id}`);
			}
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('canvas.sessionCreateFailed'));
		}
	}

	async function removeSession(id: number) {
		if (!confirm(t('canvas.confirmDeleteChat'))) return;
		try {
			await agentApi.deleteSession(id);
			if (activeId === id) activeId = null;
			await client.invalidateQueries({ queryKey: ['agent-sessions'] });
			toast.success(t('canvas.sessionDeleted'));
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('canvas.sessionDeleteFailed'));
		}
	}

	const linkableProjectsQuery = createQuery({
		queryKey: ['agent-linkable-projects'],
		queryFn: agentApi.listLinkableProjects,
		enabled: activeSession?.project_id == null,
	});

	async function linkActiveSession(pid: number) {
		if (!Number.isFinite(pid) || pid <= 0 || !activeSession || running) return;
		try {
			await agentApi.patchSession(activeSession.id, { project_id: pid });
			await client.invalidateQueries({ queryKey: ['agent-sessions'] });
			await client.invalidateQueries({ queryKey: ['agent-session', activeSession.id] });
			// The followProject effect picks this up and moves to the project canvas.
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('canvas.linkFailed'));
		}
	}

	async function renameSession(id: number, title: string) {
		try {
			await agentApi.patchSession(id, { title });
			await client.invalidateQueries({ queryKey: ['agent-sessions'] });
			if (activeId === id) {
				await client.invalidateQueries({ queryKey: ['agent-session', id] });
			}
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('canvas.sessionRenameFailed'));
		}
	}

	async function renameCanvas(title: string) {
		try {
			await canvasApi.patchCanvas(canvasId, { title });
			await client.invalidateQueries({ queryKey: ['canvas', canvasId] });
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('canvas.renameFailed'));
		}
	}

	async function unlinkActiveSession() {
		if (!activeSession || canvas?.project_id == null || running) return;
		const name = canvas.project?.title ?? 'this project';
		if (
			!confirm(
				`Unlink this chat from "${name}"? The chat keeps its history and becomes a Sandbox chat — the project itself is untouched.`,
			)
		)
			return;
		const sid = activeSession.id;
		try {
			await agentApi.patchSession(sid, { unlink: true });
			await client.invalidateQueries({ queryKey: ['agent-sessions'] });
			const graph = await canvasApi.ensureForSession(sid);
			goto(`/canvas/${graph.canvas.id}?session=${sid}`);
			toast.success(t('canvas.chatUnlinked'));
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('canvas.unlinkFailed'));
		}
	}

	const sendMutation = createMutation({
		mutationFn: (payload: AgentComposerPayload) => agentApi.postMessage(activeId!, payload),
		onMutate: () => {
			if (activeId != null) {
				const s = sessions.find((x) => x.id === activeId);
				const steering = Boolean(s?.running || s?.status === 'running');
				if (!steering) {
					agentRuntime.resetStream();
					client.setQueryData<AgentSession & { messages: AgentMessage[]; plan?: AgentPlan | null }>(
						['agent-session', activeId],
						(old) => (old ? { ...old, plan: null } : old),
					);
				}
			}
		},
		onSuccess: async () => {
			await client.invalidateQueries({ queryKey: ['agent-session', activeId] });
			await client.invalidateQueries({ queryKey: ['agent-sessions'] });
		},
		onError: (err) => {
			toast.error(err instanceof Error ? err.message : t('canvas.sendFailed'));
		},
	});

	async function cancelRun() {
		if (activeId == null) return;
		try {
			await agentApi.cancel(activeId);
			await client.invalidateQueries({ queryKey: ['agent-sessions'] });
			await client.invalidateQueries({ queryKey: ['agent-session', activeId] });
			toast.info(t('canvas.runCancelled'));
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('canvas.cancelFailed'));
		}
	}

	async function handleSend(payload: AgentComposerPayload) {
		if (activeId != null) {
			$sendMutation.mutate(payload);
			return;
		}
		try {
			const s = await agentApi.createSession(canvas?.project_id ? { project_id: canvas.project_id } : {});
			await client.invalidateQueries({ queryKey: ['agent-sessions'] });
			activeId = s.id;
			$sendMutation.mutate(payload);
		} catch (err) {
			toast.error(err instanceof Error ? err.message : t('canvas.sessionCreateFailed'));
		}
	}

	function handleQuestionAnswer(option: string, _scope: string, questionSeq: number) {
		if (running || activeId == null) return;
		handleSend({ content: option, mentions: [], attachments: [], answer_to: questionSeq });
	}

	onMount(() => {
		const stop = connectEvents((ev) => {
			if (ev.type === 'events.resync') {
				client.invalidateQueries({ queryKey: ['agent-sessions'] });
				if (activeId != null) {
					client.invalidateQueries({ queryKey: ['agent-session', activeId] });
					client.invalidateQueries({ queryKey: ['agent-project-jobs'] });
					client.invalidateQueries({ queryKey: ['playground-jobs'] });
				}
				client.invalidateQueries({ queryKey: ['canvas', canvasId] });
				return;
			} else if (ev.type === 'canvas.updated') {
				if ((ev.data?.canvas_id as number | undefined) === canvasId) {
					client.invalidateQueries({ queryKey: ['canvas', canvasId] });
				}
				return;
			} else if (ev.type === 'shot.capture.saved' || ev.type === 'shot.updated') {
				stageSignal += 1;
				return;
			} else if (agentRuntime.handleAgentEvent(ev)) {
				return;
			} else if (
				ev.type === 'story.ready' ||
				ev.type === 'job.created' ||
				ev.type === 'job.started' ||
				ev.type === 'job.completed' ||
				ev.type === 'job.failed'
			) {
				client.invalidateQueries({ queryKey: ['agent-sessions'] });
				client.invalidateQueries({ queryKey: ['agent-project-jobs'] });
				client.invalidateQueries({ queryKey: ['playground-jobs'] });
				client.invalidateQueries({ queryKey: ['canvas', canvasId] });
				client.invalidateQueries({ queryKey: ['canvas-assets'] });
				client.invalidateQueries({ queryKey: ['canvas-scenes'] });
				if (ev.type === 'job.completed') {
					void materializeJobArtifact(ev.data);
				}
			}
		});
		return stop;
	});

	// ---- artifacts from job events -------------------------------------------

	async function materializeJobArtifact(data: Record<string, unknown> | undefined) {
		const jobId = Number(data?.job_id ?? NaN);
		if (!Number.isFinite(jobId)) return;
		const clipId = Number(data?.clip_id);
		if (Number.isFinite(clipId) && clipId > 0) return;
		const evPid = data?.project_id == null ? null : Number(data.project_id);
		const evCanvas = Number(data?.canvas_id);
		if (Number.isFinite(evCanvas)) {
			if (evCanvas !== canvasId) return;
		} else if (canvas?.project_id != null) {
			if (evPid !== canvas.project_id) return;
		} else {
			if (!activeSession) return;
			if (data?.source !== 'agent') return;
		}
		try {
			const outputs = (data?.outputs as string[] | undefined) ?? [];
			const outPath = outputs.find((p) => p && p.trim()) ?? null;
			if (!outPath) return;
			const graph = await canvasApi.get(canvasId);
			// The output card is named after the card it came from (the agent
			// names batch cards "01 - Okinawa shoreline…"). A prompt snippet is
			// only the fallback: batch prompts share their opening line, so
			// every output card read "Editorial fashion photograph, single…"
			// and looked like a duplicate.
			const sourceCard = graph.nodes.find(
				(n) => n.type === 'workflow' && n.job_id === jobId && (n.title ?? '').trim(),
			);
			const prompt = String(data?.prompt ?? '').trim();
			const label = sourceCard
				? `${(sourceCard.title ?? '').trim()} · #${jobId}`
				: prompt
					? `${prompt.slice(0, 48)}${prompt.length > 48 ? '…' : ''} · #${jobId}`
					: `Job ${jobId} output`;
			const existing = graph.nodes.find(
				(n) => (n.type === 'image' || n.type === 'video') && n.job_id === jobId,
			);
			if (existing) {
				if (!existing.artifact_path) {
					await canvasApi.patchNode(canvasId, existing.id, {
						artifact_path: outPath,
						status: 'done',
					});
					await client.invalidateQueries({ queryKey: ['canvas', canvasId] });
				} else if (
					existing.title === `Job ${jobId} output` ||
					/^Job \d+ output$/.test(existing.title ?? '')
				) {
					await canvasApi.patchNode(canvasId, existing.id, { title: label });
					await client.invalidateQueries({ queryKey: ['canvas', canvasId] });
				}
				return;
			}
			const isVideo = /\.(mp4|webm)$/i.test(outPath);
			const kind = isVideo ? 'video' : 'image';
			await canvasApi.createNode(canvasId, {
				type: kind,
				title: label,
				artifact_path: outPath,
				job_id: jobId,
				status: 'done',
			});
			await client.invalidateQueries({ queryKey: ['canvas', canvasId] });
		} catch {
			// background refresh failure is non-fatal; polling also corrects status
		}
	}

	// ---- collapsible panels + chat splitter ----------------------------------

	let railCollapsed = $state(storageGet(RAIL_KEY) === '1');
	let chatCollapsed = $state(storageGet(CHAT_KEY) === '1');

	function toggleRail() {
		railCollapsed = !railCollapsed;
		storageSet(RAIL_KEY, railCollapsed ? '1' : '0');
	}
	function toggleChat() {
		chatCollapsed = !chatCollapsed;
		storageSet(CHAT_KEY, chatCollapsed ? '1' : '0');
	}

	const CHAT_W_KEY = 'calliope.canvas.chatWidth';
	const CHAT_MIN_PX = 420;
	const CHAT_DEFAULT_PX = 480;

	let chatWidth = $state(CHAT_DEFAULT_PX);
	let dragging = $state(false);

	function clampChatWidth(px: number): number {
		const viewport = typeof window === 'undefined' ? 1440 : window.innerWidth;
		// Max 40% of the total screen width (the same rule as the Scene Mockup panel).
		const max = Math.max(200, Math.floor(viewport * 0.4));
		const min = Math.min(CHAT_MIN_PX, max);
		return Math.min(Math.max(Math.round(px), min), max);
	}

	$effect(() => {
		const raw = Number(storageGet(CHAT_W_KEY));
		if (Number.isFinite(raw) && raw > 0) chatWidth = clampChatWidth(raw);
		const onResize = () => (chatWidth = clampChatWidth(chatWidth));
		window.addEventListener('resize', onResize);
		return () => window.removeEventListener('resize', onResize);
	});

	function startDrag(e: MouseEvent) {
		if (e.button !== 0) return;
		e.preventDefault();
		dragging = true;
		document.body.style.userSelect = 'none';
		document.body.style.cursor = 'col-resize';
		const startX = e.clientX;
		const startWidth = chatWidth;
		const onMove = (ev: MouseEvent) => {
			chatWidth = clampChatWidth(startWidth + (startX - ev.clientX));
		};
		const onUp = () => {
			dragging = false;
			document.body.style.userSelect = '';
			document.body.style.cursor = '';
			storageSet(CHAT_W_KEY, String(Math.round(chatWidth)));
			document.removeEventListener('mousemove', onMove);
			document.removeEventListener('mouseup', onUp);
		};
		document.addEventListener('mousemove', onMove);
		document.addEventListener('mouseup', onUp);
	}

	const SUGGESTIONS: { label: string; prompt: string }[] = [
		{
			label: t('canvas.suggestFilm'),
			prompt: 'Create a new film project and guide me through drafting the story.',
		},
		{
			label: t('canvas.suggestStory'),
			prompt: 'Draft a storyline — beats, characters, environments, and misc. items.',
		},
	];
</script>

<div class="canvas-root shell">
	<AppHeader active="canvas" />

	{#if $canvasQuery.isError}
		<div class="load-error" role="alert">
			{t('canvas.loadFailed')}
			{#if $canvasQuery.error instanceof Error}
				— {$canvasQuery.error.message}
			{/if}
		</div>
	{:else if canvas}
		<div class="workspace">
			<AgentSessionSidebar
				{sessions}
				{activeId}
				onSelect={selectSession}
				onNewSandbox={newSandbox}
				onNewProjectChat={newProjectChat}
				onDelete={removeSession}
				onRename={renameSession}
				collapsed={railCollapsed}
				onToggleCollapse={toggleRail}
			/>

			<CanvasWorkspace
				{canvasId}
				graph={$canvasQuery.data ?? null}
				graphLoading={$canvasQuery.isLoading}
				{jobs}
				workflows={enabledWorkflows}
				{stageSignal}
				onRename={renameCanvas}
				onUnlink={unlinkActiveSession}
				onLink={linkActiveSession}
				linkableProjects={$linkableProjectsQuery.data ?? []}
				{activeSession}
				{running}
				onSendToAgent={setComposerDraft}
			/>

			{#if !chatCollapsed}
				<button
					type="button"
					class="chat-splitter"
					class:dragging
					aria-label={t('canvas.resizePanel', { width: Math.round(chatWidth) })}
					onmousedown={startDrag}
					onkeydown={(e) => {
						if (e.key === 'ArrowLeft') {
							e.preventDefault();
							chatWidth = clampChatWidth(chatWidth + 24);
							storageSet(CHAT_W_KEY, String(Math.round(chatWidth)));
						} else if (e.key === 'ArrowRight') {
							e.preventDefault();
							chatWidth = clampChatWidth(chatWidth - 24);
							storageSet(CHAT_W_KEY, String(Math.round(chatWidth)));
						}
					}}
				></button>
				<aside class="chat-panel" style:width="{chatWidth}px">
					<header class="chat-head">
						<div class="chat-title-block">
							{#if activeSession}
								<span class="chat-title">{activeSession.title}</span>
							{:else}
								<span class="chat-title muted">{t('canvas.noChatSelected')}</span>
							{/if}
						</div>
						<button
							type="button"
							class="chat-toggle"
							onclick={toggleChat}
							title={t('canvas.collapseChat')}
							aria-label={t('canvas.collapseChat')}
						>
							<Icon name="chevron-right" size={16} />
						</button>
					</header>
					<AgentChat
						{messages}
						liveTools={agentRuntime.liveTools}
						streaming={agentRuntime.streaming}
						streamingReasoning={agentRuntime.streamingReasoning}
						{jobs}
						{running}
						loading={activeId != null && $sessionQuery.isLoading}
						suggestions={SUGGESTIONS}
						onSuggestion={setComposerDraft}
						onAnswer={handleQuestionAnswer}
						sessionId={activeId}
						onReviewed={async (summary) => {
							toast.success(summary);
							await client.invalidateQueries({ queryKey: ['agent-project-jobs'] });
							await client.invalidateQueries({ queryKey: ['playground-jobs'] });
							if (activeId != null) {
								await client.invalidateQueries({ queryKey: ['agent-session', activeId] });
							}
						}}
					/>
					{#if running && plan && plan.tasks.length > 0}
						<AgentPlanPanel {plan} />
					{/if}
					{#key activeId}
						<AgentComposer
							{running}
							draft={composerDraft}
							draftNonce={composerNonce}
							workflows={enabledWorkflows}
							routerOption={routerRowLabel}
							skills={skillOptions}
							onSend={handleSend}
							onCancel={cancelRun}
						/>
					{/key}
				</aside>
			{:else}
				<button
					type="button"
					class="chat-expand"
					onclick={toggleChat}
					title={t('canvas.expandChat')}
					aria-label={t('canvas.expandChat')}
				>
					<Icon name="sparkle" size={14} />
					<span>{t('canvas.agentButton')}</span>
				</button>
			{/if}
		</div>
	{/if}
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
	.load-error {
		padding: 24px;
		color: var(--text-secondary);
		border: 1px solid var(--border);
		border-radius: var(--radius-md);
		margin: 24px;
	}
	.chat-panel {
		flex-shrink: 0;
		border-left: 1px solid var(--border);
		background: var(--bg-surface);
		display: flex;
		flex-direction: column;
		min-height: 0;
		min-width: 0;
	}
	.chat-splitter {
		width: 7px;
		flex-shrink: 0;
		padding: 0;
		border: none;
		background: transparent;
		cursor: col-resize;
		margin-left: -3px;
		margin-right: -3px;
		z-index: 6;
		position: relative;
		transition: background 0.12s;
	}
	.chat-splitter:hover,
	.chat-splitter.dragging,
	.chat-splitter:focus-visible {
		background: color-mix(in srgb, var(--accent) 45%, transparent);
		outline: none;
	}
	.chat-head {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: var(--space-sm);
		padding: 10px 14px;
		border-bottom: 1px solid var(--border);
		flex-shrink: 0;
	}
	.chat-title-block {
		min-width: 0;
	}
	.chat-title {
		font-size: 13px;
		font-weight: 600;
		color: var(--text-primary);
	}
	.chat-title.muted {
		color: var(--text-muted);
		font-weight: 400;
	}
	.chat-toggle,
	.chat-expand {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		gap: 6px;
		border: 1px solid var(--border);
		background: var(--bg-elevated);
		color: var(--text-secondary);
		border-radius: 999px;
		cursor: pointer;
		font-family: inherit;
		flex-shrink: 0;
	}
	.chat-toggle {
		width: 30px;
		height: 30px;
	}
	.chat-toggle:hover,
	.chat-expand:hover {
		color: var(--text-primary);
		border-color: var(--accent);
	}
	.chat-toggle:focus-visible,
	.chat-expand:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}
	.chat-expand {
		/* Below the canvas top bar (43px, z-index 21): at top:14 the pill was
		   painted underneath the bar and could not be seen or clicked. */
		position: absolute;
		right: 14px;
		top: 55px;
		z-index: 22;
		padding: 8px 14px;
		font-size: 12px;
		font-weight: 600;
		color: var(--text-primary);
		box-shadow: 0 8px 30px rgba(0, 0, 0, 0.35);
	}
	.chat-expand:hover {
		color: var(--accent);
	}
</style>
