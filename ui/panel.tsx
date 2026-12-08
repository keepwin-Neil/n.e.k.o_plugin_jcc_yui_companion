import { ActionButton, Alert, Card, Heading, Inline, Page, RefreshButton, Stack, StatusBadge, Text, useEffect, useState } from "@neko/plugin-ui"
import type { PluginSurfaceProps } from "@neko/plugin-ui"

type PersonaOption = { id: string; label: string; approach?: string; preview: string }
type CatalogueIssue = { resource: string; status: "stale" | "unavailable"; checked_at?: string }

type CompanionState = {
  mode?: "idle" | "quiet" | "watching"
  look_pending?: boolean
  look_status?: string
  look_failed?: boolean
  vision_acknowledged?: boolean
  match_needs_confirmation?: boolean
  match_confirmation_round?: string | null
  waiting_for_board?: boolean
  mouse_assist?: boolean
  mouse_passthrough?: boolean
  mouse_passthrough_issue?: "host_layout" | "failed"
  invite_on_launch?: boolean
  launch_invitation?: string
  persona?: string
  personas?: PersonaOption[]
  role?: string
  catalogue?: { season: string; version: string; checked_at: string; stale: boolean; issues?: CatalogueIssue[] } | null
  equipment_catalogue?: { status: "checking" | "current" | "stale" | "unavailable"; version?: string; checked_at?: string }
}

export default function Panel(props: PluginSurfaceProps<CompanionState>) {
  const { state, actions, t } = props
  const [error, setError] = useState("")
  const control = actions.find((action) => action.id === "companion_control")
  const invitation = actions.find((action) => action.id === "set_launch_invitation")
  const answerInvitation = actions.find((action) => action.id === "answer_launch_invitation")
  const changePersona = actions.find((action) => action.id === "set_companion_persona")
  const personas = state?.personas ?? []
  const currentPersona = personas.find((persona) => persona.id === state?.persona)
  const equipment = state?.equipment_catalogue
  const mode = control ? state?.mode : undefined
  const active = mode === "quiet" || mode === "watching"
  const matchNeedsConfirmation = state?.match_needs_confirmation === true
  const inviteToken = mode === "idle" && !matchNeedsConfirmation && answerInvitation ? state?.launch_invitation : undefined
  const canStartWatching = !matchNeedsConfirmation && (mode === "idle" || mode === "quiet")
  const watchAction = inviteToken ? answerInvitation : canStartWatching ? control : undefined
  let statusMessage = mode ? t(`mode.${mode}.hint`) : t("panel.startPlugin")
  if (matchNeedsConfirmation) {
    statusMessage = state?.match_confirmation_round
      ? t("panel.confirmEarlierRound", { round: state.match_confirmation_round })
      : t("panel.confirmMatch")
  } else if (inviteToken) {
    statusMessage = t("panel.invite")
  } else if (state?.waiting_for_board && (mode === "watching" || state?.look_pending) && !state?.look_failed) {
    statusMessage = t("panel.waitingForBoard")
  } else if (state?.look_status) {
    const message = t(`look.${state.look_status}`, { role: state.role })
    statusMessage = state.look_failed ? t("look.failed", { message }) : message
  }
  const monitorStatus = mode !== undefined && (
    mode !== "idle" || state?.invite_on_launch === true || state?.look_pending === true
    || Boolean(state?.look_status) || equipment?.status === "checking" || matchNeedsConfirmation
  )
  const showError = (problem: Error) => setError(problem.message || t("panel.actionFailed"))
  const clearError = () => setError("")
  const personaLabel = (persona: PersonaOption) => t(`persona.${persona.id}.label`, { defaultValue: persona.label })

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

  return (
    <Page title={t("panel.title")}>
      <Card>
        <Stack gap={12}>
          <Inline gap={12} wrap align="center">
            <StatusBadge tone={mode ? "success" : "warning"}>{mode ? t(`mode.${mode}.label`) : t("panel.waiting")}</StatusBadge>
            {state?.mouse_passthrough && <StatusBadge tone="success">{t("panel.mouseReady")}</StatusBadge>}
            {state?.role && <Text>{t("panel.role", { role: state.role })}</Text>}
          </Inline>
          <Text>{statusMessage}</Text>
          {state?.mouse_passthrough_issue && (
            <Alert tone="warning" message={t(`mouse.${state.mouse_passthrough_issue}`)} />
          )}
          {(watchAction || (active && !matchNeedsConfirmation)) && !state?.vision_acknowledged && (
            <Alert tone="info" message={t("panel.visionNotice")} />
          )}
          <Inline gap={8} wrap>
            {watchAction && (
              <ActionButton
                action={watchAction}
                values={inviteToken ? { token: inviteToken, decision: "watch" } : { action: "watch" }}
                tone={mode === "quiet" ? "default" : "primary"}
                onResult={clearError}
                onError={showError}
              >
                {t("mode.watching.label")}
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
                  {t("mode.quiet.label")}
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
            {control && (active || matchNeedsConfirmation) && (
              <>
                {matchNeedsConfirmation ? (
                  <ActionButton action={control} values={{ action: "resume_match" }} tone="primary" onResult={clearError} onError={showError}>
                    {t("panel.resumeMatch")}
                  </ActionButton>
                ) : (
                  <ActionButton action={control} values={{ action: "look" }} tone="primary" onResult={clearError} onError={showError}>
                    {t("panel.look")}
                  </ActionButton>
                )}
                <ActionButton action={control} values={{ action: "new_match" }} onResult={clearError} onError={showError}>
                  {t("panel.newMatch")}
                </ActionButton>
                {mode === "watching" && (
                  <ActionButton action={control} values={{ action: "quiet" }} onResult={clearError} onError={showError}>
                    {t("panel.pauseWatching")}
                  </ActionButton>
                )}
                {active && (!state?.mouse_passthrough_issue || state.mouse_assist) && (
                  <ActionButton
                    action={control}
                    values={{ action: state?.mouse_assist ? "restore_mouse" : "pass_mouse" }}
                    onResult={clearError}
                    onError={showError}
                  >
                    {t(state?.mouse_assist ? "panel.restoreMouse" : "panel.passMouse")}
                  </ActionButton>
                )}
                <ActionButton action={control} values={{ action: "stop" }} onResult={clearError} onError={showError}>
                  {t("panel.stop")}
                </ActionButton>
              </>
            )}
            <RefreshButton label={t("panel.refresh")} onRefresh={clearError} onError={showError} />
          </Inline>
          {invitation && typeof state?.invite_on_launch === "boolean" && (
            <Inline gap={8} wrap align="center">
              <Text>{t("panel.inviteOnLaunch")}</Text>
              <ActionButton
                action={invitation}
                values={{ enabled: !state.invite_on_launch }}
                onResult={clearError}
                onError={showError}
              >
                {state.invite_on_launch ? t("panel.disableInvite") : t("panel.enableInvite")}
              </ActionButton>
            </Inline>
          )}
          {control && (
            <Text>{state?.catalogue
              ? t(state.catalogue.stale ? "panel.catalogueStale" : "panel.catalogueVersion", {
                  season: state.catalogue.season,
                  version: state.catalogue.version,
                  time: new Date(state.catalogue.checked_at).toLocaleString(),
                })
              : t("panel.catalogueUnchecked")}
            </Text>
          )}
          {control && equipment && (
            <Text>{t(`panel.equipmentCatalogue.${equipment.status}`, {
              version: equipment.version ?? "",
              time: equipment.checked_at ? new Date(equipment.checked_at).toLocaleString() : "",
            })}</Text>
          )}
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
      {changePersona && currentPersona && (
        <Card>
          <Stack gap={8}>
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
      {error && <Alert tone="danger" message={error} />}
    </Page>
  )
}
