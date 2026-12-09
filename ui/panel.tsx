import {
  ActionButton,
  Alert,
  Button,
  Card,
  FileDownload,
  Grid,
  Heading,
  Inline,
  Page,
  RefreshButton,
  Stack,
  StatCard,
  StatusBadge,
  Text,
  useEffect,
  useState,
} from "@neko/plugin-ui"
import type { PluginSurfaceProps } from "@neko/plugin-ui"

const tacticsPath = "/ui/plugins/jcc_yui_companion?tab=panel&surface=tactics"
const chatModes = ["auto", "game", "daily"] as const

type PersonaOption = { id: string; label: string; approach?: string; preview: string }
type ChatMode = typeof chatModes[number]
type CatalogueIssue = { resource: string; status: "stale" | "unavailable"; checked_at?: string }
type DisplayMode = "normal" | "focus" | "fullscreen"
type CompanionState = {
  mode?: "idle" | "quiet" | "watching"
  look_pending?: boolean
  look_status?: string
  look_failed?: boolean
  look_feedback?: string
  vision_acknowledged?: boolean
  match_needs_confirmation?: boolean
  match_confirmation_round?: string | null
  waiting_for_board?: boolean
  mouse_assist?: boolean
  mouse_passthrough?: boolean
  mouse_passthrough_issue?: "host_layout" | "failed"
  invite_on_launch?: boolean
  launch_invitation?: string
  game_detected?: boolean
  game_chat?: { preference: ChatMode; active: boolean; detection_available: boolean }
  board_window_available?: boolean
  match_facts?: { round?: string; health?: number; gold?: number; level?: number }
  persona?: string
  personas?: PersonaOption[]
  role?: string
  catalogue?: { season: string; version: string; checked_at: string; stale: boolean; issues?: CatalogueIssue[] } | null
  equipment_catalogue?: { status: "checking" | "current" | "stale" | "unavailable"; version?: string; checked_at?: string }
}

export default function Panel(props: PluginSurfaceProps<CompanionState>) {
  const { state, actions, t } = props
  const [error, setError] = useState("")
  const [displayMode, setDisplayMode] = useState<DisplayMode>("normal")
  const control = actions.find((action) => action.id === "companion_control")
  const invitation = actions.find((action) => action.id === "set_launch_invitation")
  const answerInvitation = actions.find((action) => action.id === "answer_launch_invitation")
  const changePersona = actions.find((action) => action.id === "set_companion_persona")
  const changeChatMode = actions.find((action) => action.id === "set_game_chat_mode")
  const personas = state?.personas ?? []
  const currentPersona = personas.find((persona) => persona.id === state?.persona)
  const equipment = state?.equipment_catalogue
  const mode = control ? state?.mode : undefined
  const gameChat = changeChatMode ? state?.game_chat : undefined
  const active = mode === "quiet" || mode === "watching"
  const matchNeedsConfirmation = state?.match_needs_confirmation === true
  const inviteToken = mode === "idle" && !matchNeedsConfirmation && answerInvitation ? state?.launch_invitation : undefined
  const canStartWatching = !matchNeedsConfirmation && (mode === "idle" || mode === "quiet")
  const watchAction = inviteToken ? answerInvitation : canStartWatching ? control : undefined
  const facts = state?.match_facts ?? {}
  const statusTone = mode === "watching" ? "success" : mode === "quiet" ? "info" : "default"
  const tacticsUrl = props.host?.origin ? new URL(tacticsPath, props.host.origin).href : undefined

  let statusMessage = mode ? t(`mode.${mode}.hint`) : t("panel.startPlugin")
  if (matchNeedsConfirmation) {
    statusMessage = state?.match_confirmation_round
      ? t("panel.confirmEarlierRound", { round: state.match_confirmation_round })
      : t("panel.confirmMatch")
  } else if (inviteToken) {
    statusMessage = t("panel.invite")
  } else if (state?.waiting_for_board) {
    statusMessage = t("panel.waitingForBoard")
  } else if (state?.look_pending || state?.look_feedback) {
    statusMessage = state.look_feedback ?? t("panel.waitingForBoard")
  }

  const monitorStatus = mode !== undefined && (
    mode !== "idle" || state?.invite_on_launch === true || state?.look_pending === true
    || Boolean(state?.look_status) || equipment?.status === "checking" || matchNeedsConfirmation
    || gameChat?.preference === "auto"
  )
  const showError = (problem: Error) => setError(problem.message || t("panel.actionFailed"))
  const clearError = () => setError("")
  const personaLabel = (persona: PersonaOption) => t(`persona.${persona.id}.label`, { defaultValue: persona.label })

  useEffect(() => {
    let mounted = true
    let unsubscribe = () => {}
    props.api.display.getState()
      .then((display) => {
        if (mounted) setDisplayMode(display.mode)
      })
      .catch(() => {})
    unsubscribe = props.api.display.onStateChange((display) => {
      if (mounted) setDisplayMode(display.mode)
    })
    return () => {
      mounted = false
      unsubscribe()
    }
  }, [props.api])

  useEffect(() => {
    if (!monitorStatus) return
    let refreshing = false
    const timer = setInterval(async () => {
      if (refreshing) return
      refreshing = true
      try {
        await props.api.refresh()
      } catch {
        // The next tick can refresh again after a transient host failure.
      } finally {
        refreshing = false
      }
    }, 2000)
    return () => clearInterval(timer)
  }, [props.api, monitorStatus])

  async function toggleFocusMode() {
    clearError()
    try {
      const result = displayMode === "normal"
        ? await props.api.display.requestMode("focus")
        : await props.api.display.exit()
      setDisplayMode(result.state.mode)
      if (result.status !== "applied") {
        setError(t(`panel.focusResult.${result.status}`, { defaultValue: t("panel.focusFailed") }))
      }
    } catch (problem) {
      showError(problem instanceof Error ? problem : new Error(String(problem)))
    }
  }

  return (
    <Page title={t("panel.title")} subtitle={t("panel.subtitle")}>
      <Stack gap={16}>
        <Card>
          <Stack gap={14}>
            <Inline gap={10} wrap align="center" justify="space-between">
              <Inline gap={10} wrap align="center">
                <StatusBadge tone={statusTone}>{mode ? t(`mode.${mode}.label`) : t("panel.waiting")}</StatusBadge>
                {gameChat && (
                  <StatusBadge tone={gameChat.active ? "info" : "default"}>
                    {t(gameChat.active ? "gameChat.activeGame" : "gameChat.activeDaily")}
                  </StatusBadge>
                )}
                <StatusBadge tone={state?.game_detected ? "success" : "default"}>
                  {t(state?.game_detected ? "panel.gameDetected" : "panel.gameNotDetected")}
                </StatusBadge>
                {state?.mouse_passthrough && <StatusBadge tone="success">{t("panel.mouseReady")}</StatusBadge>}
                {state?.role && <Text>{t("panel.role", { role: state.role })}</Text>}
              </Inline>
              <Inline gap={8} wrap>
                {tacticsUrl && <FileDownload href={tacticsUrl} label={t("panel.openTacticsBrowser")} tone="default" />}
                <Button tone={displayMode !== "normal" ? "success" : "default"} onClick={toggleFocusMode}>
                  {t(displayMode === "normal" ? "panel.openFocus" : "panel.exitFocus")}
                </Button>
                <RefreshButton label={t("panel.refresh")} onRefresh={clearError} onError={showError} />
              </Inline>
            </Inline>

            <Heading>{t("panel.companionTitle")}</Heading>
            <Text>{statusMessage}</Text>

            {matchNeedsConfirmation && (
              <Alert tone="warning" message={statusMessage} />
            )}
            {state?.mouse_passthrough_issue && (
              <Alert tone="warning" message={t(`mouse.${state.mouse_passthrough_issue}`)} />
            )}
            {(watchAction || active) && !state?.vision_acknowledged && (
              <Alert tone="info" message={t("panel.visionNotice")} />
            )}

            <Inline gap={8} wrap>
              {watchAction && (
                <ActionButton
                  action={watchAction}
                  values={inviteToken ? { token: inviteToken, decision: "watch" } : { action: "watch" }}
                  tone="primary"
                  onResult={clearError}
                  onError={showError}
                >
                  {t(inviteToken ? "panel.acceptAndWatch" : "mode.watching.label")}
                </ActionButton>
              )}
              {answerInvitation && inviteToken && (
                <>
                  <ActionButton
                    action={answerInvitation}
                    values={{ token: inviteToken, decision: "accept" }}
                    onResult={clearError}
                    onError={showError}
                  >
                    {t("panel.acceptQuietly")}
                  </ActionButton>
                  <ActionButton
                    action={answerInvitation}
                    values={{ token: inviteToken, decision: "skip" }}
                    onResult={clearError}
                    onError={showError}
                  >
                    {t("panel.skipInvite")}
                  </ActionButton>
                </>
              )}
              {control && mode === "idle" && !inviteToken && !matchNeedsConfirmation && (
                <ActionButton action={control} values={{ action: "start" }} onResult={clearError} onError={showError}>
                  {t("mode.quiet.label")}
                </ActionButton>
              )}
              {control && active && !matchNeedsConfirmation && (
                <>
                  <ActionButton action={control} values={{ action: "look" }} tone="primary" onResult={clearError} onError={showError}>
                    {t("panel.look")}
                  </ActionButton>
                  {mode === "watching" && (
                    <ActionButton action={control} values={{ action: "quiet" }} onResult={clearError} onError={showError}>
                      {t("panel.pauseWatching")}
                    </ActionButton>
                  )}
                  <ActionButton action={control} values={{ action: "new_match" }} onResult={clearError} onError={showError}>
                    {t("panel.newMatch")}
                  </ActionButton>
                  <ActionButton action={control} values={{ action: "stop" }} onResult={clearError} onError={showError}>
                    {t("panel.stop")}
                  </ActionButton>
                </>
              )}
              {control && state && (!state.mouse_passthrough_issue || state.mouse_assist) && (
                <ActionButton
                  action={control}
                  values={{ action: state.mouse_assist ? "restore_mouse" : "pass_mouse" }}
                  onResult={clearError}
                  onError={showError}
                >
                  {t(state.mouse_assist ? "panel.restoreMouse" : "panel.passMouse")}
                </ActionButton>
              )}
              {control && matchNeedsConfirmation && (
                <>
                  <ActionButton action={control} values={{ action: "resume_match" }} tone="primary" onResult={clearError} onError={showError}>
                    {t("panel.resumeMatch")}
                  </ActionButton>
                  <ActionButton action={control} values={{ action: "new_match" }} onResult={clearError} onError={showError}>
                    {t("panel.newMatch")}
                  </ActionButton>
                </>
              )}
            </Inline>
          </Stack>
        </Card>

        {changeChatMode && gameChat && (
          <Card>
            <Inline gap={12} wrap align="center" justify="space-between">
              <Stack gap={4}>
                <Heading>{t("gameChat.title")}</Heading>
                <Text>{t(
                  gameChat.preference === "auto" && !gameChat.detection_available
                    ? "gameChat.detectionUnavailable"
                    : "gameChat.hint",
                )}</Text>
              </Stack>
              <Inline gap={8} wrap>
                {chatModes.map((option) => (
                  <ActionButton
                    key={option}
                    action={changeChatMode}
                    values={{ game_mode: option }}
                    tone={gameChat.preference === option ? "success" : "default"}
                    onResult={clearError}
                    onError={showError}
                  >
                    {t(`gameChat.${option}`)}
                  </ActionButton>
                ))}
              </Inline>
            </Inline>
          </Card>
        )}

        <Grid cols={4}>
          {(["round", "health", "gold", "level"] as const).map((key) => (
            <StatCard
              key={key}
              label={t(`panel.metric.${key}`)}
              value={facts[key] ?? "—"}
            />
          ))}
        </Grid>

        {invitation && typeof state?.invite_on_launch === "boolean" && (
          <Card>
            <Inline gap={12} wrap align="center" justify="space-between">
              <Stack gap={4}>
                <Heading>{t("panel.inviteTitle")}</Heading>
                <Text>{t("panel.inviteDescription")}</Text>
              </Stack>
              <ActionButton
                action={invitation}
                values={{ enabled: !state.invite_on_launch }}
                tone={state.invite_on_launch ? "success" : "default"}
                onResult={clearError}
                onError={showError}
              >
                {t(state.invite_on_launch ? "panel.disableInvite" : "panel.enableInvite")}
              </ActionButton>
            </Inline>
          </Card>
        )}

        {changePersona && currentPersona && (
          <Card>
            <Stack gap={10}>
              <Heading>{t("panel.personas")}</Heading>
              <Inline gap={8} wrap>
                {personas.map((persona) => (
                  <ActionButton
                    key={persona.id}
                    action={changePersona}
                    values={{ persona: persona.id }}
                    tone={persona.id === currentPersona.id ? "success" : "default"}
                    onResult={clearError}
                    onError={showError}
                  >
                    {personaLabel(persona)}
                  </ActionButton>
                ))}
              </Inline>
              <Text>{t(`persona.${currentPersona.id}.approach`, { defaultValue: currentPersona.approach })}</Text>
              <Text>{t("panel.personaExample", {
                label: personaLabel(currentPersona),
                preview: t(`persona.${currentPersona.id}.preview`, { defaultValue: currentPersona.preview }),
              })}</Text>
            </Stack>
          </Card>
        )}

        <Card>
          <Stack gap={8}>
            <Heading>{t("panel.dataTitle")}</Heading>
            {state?.catalogue
              ? <Text>{t(state.catalogue.stale ? "panel.catalogueStale" : "panel.catalogueVersion", {
                  season: state.catalogue.season,
                  version: state.catalogue.version,
                  time: new Date(state.catalogue.checked_at).toLocaleString(),
                })}</Text>
              : <Text>{t("panel.catalogueUnchecked")}</Text>}
            {equipment && <Text>{t(`panel.equipmentCatalogue.${equipment.status}`, {
              version: equipment.version ?? "",
              time: equipment.checked_at ? new Date(equipment.checked_at).toLocaleString() : "",
            })}</Text>}
            {control && state?.catalogue?.issues?.filter(({ resource }) => resource !== "equipurl").map((issue) => (
              <Text key={issue.resource}>{t(
                issue.status === "stale" && issue.checked_at ? "panel.catalogueTableStale" : "panel.catalogueTableUnavailable",
                {
                  table: t(`catalogue.${issue.resource}`, { defaultValue: issue.resource }),
                  time: issue.checked_at ? new Date(issue.checked_at).toLocaleString() : "",
                },
              )}</Text>
            ))}
          </Stack>
        </Card>

        {error && <Alert tone="danger" message={error} />}
      </Stack>
    </Page>
  )
}
