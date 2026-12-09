import { ActionButton, Alert, Button, Card, Heading, Inline, Page, RefreshButton, Stack, StatusBadge, Text, useEffect, useState } from "@neko/plugin-ui"
import type { PluginSurfaceProps } from "@neko/plugin-ui"

const metrics = ["round", "health", "gold", "level"] as const
const outcomes = ["battle_win", "battle_loss", "match_win", "match_loss"] as const

type Metric = typeof metrics[number]
type Outcome = typeof outcomes[number]
type DisplayMode = "normal" | "focus" | "fullscreen"
type Lineup = {
  name: string
  lineup_id: string
  units: string[]
  carries: { hero: string; form?: string; items: string[] }[]
  fit?: {
    matching_units: string[]
    carry?: string
    carry_form?: string
    equipped_items?: string[]
    ready_items?: string[]
    craftable_items?: { item: string }[]
  }
  early_game?: string
  leveling?: string
  positioning?: string
  augments?: string
  author?: string
}
type LineupResult = {
  mode: "fit" | "browse"
  status: "ok" | "not_found" | "needs_board" | "unavailable" | "updated"
  entries: Lineup[]
  season?: string
  version?: string
  stale: boolean
}
type TacticsState = {
  role?: string
  facts?: Partial<Record<Metric, string | number>>
  match_needs_confirmation?: boolean
  has_lineup_facts?: boolean
  advice_round?: string
  advice?: { next: string; reason?: string; recheck?: string }[]
  lineups?: LineupResult
  equipment?: EquipmentResult
  reaction?: { outcome: Outcome; persona: string; round?: string }
  reaction_delivery?: { outcome: Outcome; persona: string; round?: string; submitted: boolean } | null
}
type Translate = PluginSurfaceProps<TacticsState>["t"]
type EquipmentChoice = {
  item: string
  champion: string
  form: string
  availability: "ready" | "craft" | "reference"
  location: string
  wearable: boolean
  free_slots: number | null
  additional_slots: number
  components_used?: string[]
  equipped_component?: string
  preview_required?: boolean
  reasons: string[]
  stats: string
  effect: string
}
type EquipmentResult = {
  status?: string
  advice?: string
  reason?: string
  question?: string
  version?: string
  stale?: boolean
  actions?: EquipmentChoice[]
  comparisons?: EquipmentChoice[]
  builds?: { champion: string; form: string; builds: { items: string[] }[] }[]
  unmatched_items?: string[]
}
type EquipmentAction = PluginSurfaceProps<TacticsState>["actions"][number]

function assignmentLabel(choice: EquipmentChoice, t: Translate) {
  return t("tactics.equipmentAssignment", {
    item: choice.item,
    champion: [choice.champion, choice.form].filter(Boolean).join(" · "),
  })
}

function EquipmentCard({ action, result, t, onResult, onError }: {
  action: EquipmentAction
  result?: EquipmentResult
  t: Translate
  onResult: () => void
  onError: (problem: Error) => void
}) {
  const [champion, setChampion] = useState("")
  const [form, setForm] = useState("")
  const [items, setItems] = useState("")
  const options = items.split(/[、,，]/).map((name) => name.trim()).filter(Boolean).slice(0, 3)
  const plan = result?.actions ?? []
  const comparisons = result?.comparisons ?? []
  const choices = comparisons.length ? comparisons : plan
  const fieldStyle = {
    display: "block", width: "100%", padding: "6px 8px", borderRadius: 6,
    border: "1px solid currentColor", background: "transparent", color: "inherit",
  }
  return (
    <Card>
      <Stack gap={10}>
        <Heading>{t("tactics.equipment")}</Heading>
        <Inline gap={12} wrap>
          <label>
            {t("tactics.equipmentChampion")}
            <input value={champion} onChange={(event) => setChampion(event.currentTarget.value)} maxLength={36} style={fieldStyle} />
          </label>
          <label>
            {t("tactics.equipmentForm")}
            <input value={form} onChange={(event) => setForm(event.currentTarget.value)} maxLength={36} style={fieldStyle} />
          </label>
          <label>
            {t("tactics.equipmentCompare")}
            <input value={items} onChange={(event) => setItems(event.currentTarget.value)} maxLength={110} style={fieldStyle} />
          </label>
        </Inline>
        <Inline gap={8} wrap>
          <ActionButton action={action} values={{ champion: champion.trim(), form: form.trim(), options }} tone="primary" onResult={onResult} onError={onError}>
            {t("tactics.equipmentAnalyze")}
          </ActionButton>
        </Inline>
        {result?.status === "updated" && <Text>{t("tactics.equipmentUpdated")}</Text>}
        {result?.status === "catalogue_refreshing" && <Text>{t("tactics.equipmentRefreshing")}</Text>}
        {result?.status === "catalogue_unavailable" && <Text>{t("tactics.equipmentUnavailable")}</Text>}
        {result?.stale && <Alert tone="warning" message={t("tactics.equipmentCache")} />}
        {result?.version && <Text>{t("tactics.equipmentVersion", { version: result.version })}</Text>}
        {result?.advice && <Text>{result.advice}</Text>}
        {result?.reason && !choices.length && <Text>{result.reason}</Text>}
        {result?.question && <Text>{result.question}</Text>}
        {!!result?.unmatched_items?.length && (
          <Text>{t("tactics.equipmentUnmatched", { items: result.unmatched_items.join(" · ") })}</Text>
        )}
        {comparisons.length > 0 && plan.length > 0 && (
          <Stack gap={4}>
            <Text>{t("tactics.equipmentPlan")}</Text>
            <ol>
              {plan.map((choice, index) => (
                <li key={index}>
                  <Text>{assignmentLabel(choice, t)} · {t(`tactics.equipmentAvailability.${choice.availability}`, {
                    parts: choice.components_used?.join(" · ") ?? "",
                  })}</Text>
                </li>
              ))}
            </ol>
          </Stack>
        )}
        {comparisons.length > 0 && <Text>{t("tactics.equipmentIndependent")}</Text>}
        {choices.map((choice, index) => (
          <Card key={`${choice.item}-${choice.champion}-${choice.form}-${index}`}>
            <Stack gap={6}>
              <Heading>{assignmentLabel(choice, t)}</Heading>
              <Text>{t(`tactics.equipmentAvailability.${choice.availability}`, {
                parts: choice.components_used?.join(" · ") ?? "",
              })}</Text>
              {choice.equipped_component && <Text>{t("tactics.equipmentWornPart", { part: choice.equipped_component })}</Text>}
              {!choice.wearable && <Text>{t("tactics.equipmentBlocked")}</Text>}
              {choice.wearable && choice.free_slots == null && choice.additional_slots > 0 && (
                <Text>{t("tactics.equipmentSlots", { count: choice.additional_slots })}</Text>
              )}
              {choice.location === "bench" && <Text>{t("tactics.equipmentBench")}</Text>}
              {choice.preview_required && <Text>{t("tactics.equipmentPreview")}</Text>}
              {choice.reasons.length > 0 && <Text>{choice.reasons.join(" · ")}</Text>}
              {!!choice.stats && <Text>{choice.stats}</Text>}
              {!!choice.effect && <Text>{choice.effect}</Text>}
            </Stack>
          </Card>
        ))}
        {!choices.length && result?.builds?.map((build) => (
          <Stack key={`${build.champion}-${build.form}`} gap={4}>
            {build.builds.map((option, index) => option.items.length > 0 && (
              <Text key={index}>{t("tactics.carryItems", {
                hero: [build.champion, build.form].filter(Boolean).join(" · "),
                items: option.items.join(" · "),
              })}</Text>
            ))}
          </Stack>
        ))}
      </Stack>
    </Card>
  )
}

function LineupCard({ lineup, t }: { lineup: Lineup; t: Translate; key?: string }) {
  const fit = lineup.fit
  const matchedCarry = [fit?.carry_form, fit?.carry].filter(Boolean).join(" ")
  return (
    <Card>
      <Stack gap={8}>
        <Heading>{lineup.name}</Heading>
        {lineup.units.length > 0 && <Text>{t("tactics.roster", { units: lineup.units.join(" · ") })}</Text>}
        {fit && fit.matching_units.length > 0 && (
          <Text>{t("tactics.inHand", { units: fit.matching_units.join(" · ") })}</Text>
        )}
        {fit?.equipped_items && fit.equipped_items.length > 0 && (
          <Text>{t("tactics.lineupEquipped", { hero: matchedCarry, items: fit.equipped_items.join(" · ") })}</Text>
        )}
        {fit?.ready_items && fit.ready_items.length > 0 && (
          <Text>{t("tactics.haveItems", { items: fit.ready_items.join(" · ") })}</Text>
        )}
        {fit?.craftable_items && fit.craftable_items.length > 0 && (
          <Text>{t("tactics.craftItems", { items: fit.craftable_items.map(({ item }) => item).join(" · ") })}</Text>
        )}
        {lineup.carries.map((carry) => {
          const hero = [carry.form, carry.hero].filter(Boolean).join(" ")
          return (
            <Text key={hero}>
              {carry.items.length
                ? t("tactics.carryItems", { hero, items: carry.items.join(" · ") })
                : t("tactics.carry", { hero })}
            </Text>
          )
        })}
        {(["early_game", "leveling", "positioning", "augments"] as const).map((part) => (
          lineup[part] && <Text key={part}>{t(`tactics.${part}`, { detail: lineup[part] })}</Text>
        ))}
        {lineup.author && <Text>{t("tactics.author", { name: lineup.author })}</Text>}
      </Stack>
    </Card>
  )
}

export default function Tactics(props: PluginSurfaceProps<TacticsState>) {
  const { actions, state, t } = props
  const [error, setError] = useState("")
  const [displayMode, setDisplayMode] = useState<DisplayMode>("normal")
  const findLineups = actions.find(({ id }) => id === "tactics_lineups")
  const loadEquipment = actions.find(({ id }) => id === "tactics_equipment")
  const reportOutcome = actions.find(({ id }) => id === "tactics_reaction")
  const askReaction = actions.find(({ id }) => id === "tactics_ask_reaction")
  const enabled = Boolean(findLineups)
  const role = state?.role ?? "YUI"
  const showError = (problem: Error) => setError(problem.message || t("panel.actionFailed"))
  const clearError = () => setError("")
  const visibleMetrics = metrics.filter((key) => state?.facts?.[key] != null)
  const lineups = state?.lineups
  const reaction = state?.reaction
  const reactionDelivery = state?.reaction_delivery
  const checkingMatch = state?.match_needs_confirmation === true
  const reactionWasSubmitted = Boolean(
    reactionDelivery?.submitted
    && reactionDelivery.outcome === reaction?.outcome
    && reactionDelivery.persona === reaction?.persona
    && reactionDelivery.round === reaction?.round,
  )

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
    if (!enabled) return
    let refreshing = false
    const timer = setInterval(async () => {
      if (refreshing) return
      refreshing = true
      try {
        await props.api.refresh()
      } catch {
        // Leave the last visible result available during a transient failure.
      } finally {
        refreshing = false
      }
    }, 5000)
    return () => clearInterval(timer)
  }, [enabled, props.api])

  async function toggleFocusMode() {
    setError("")
    try {
      const result = displayMode === "normal"
        ? await props.api.display.requestMode("focus")
        : await props.api.display.exit()
      setDisplayMode(result.state.mode)
      if (result.status !== "applied") {
        setError(t(`panel.focusResult.${result.status}`, { defaultValue: t("panel.focusFailed") }))
      }
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : String(problem))
    }
  }

  return (
    <Page title={t("tactics.title")} subtitle={t("tactics.subtitle")}>
      <Stack gap={16}>
        {!enabled && <Alert tone="warning" message={t("panel.startPlugin")} />}
        {checkingMatch && <Alert tone="info" message={t("tactics.confirmMatch")} />}
        {enabled && (
          <Card>
            <Stack gap={10}>
              <Inline gap={10} wrap align="center" justify="space-between">
                <Heading>{t("tactics.match")}</Heading>
                <Inline gap={8} wrap>
                  <Button tone={displayMode !== "normal" ? "success" : "default"} onClick={toggleFocusMode}>
                    {t(displayMode === "normal" ? "panel.openFocus" : "panel.exitFocus")}
                  </Button>
                  <RefreshButton label={t("panel.refresh")} onRefresh={clearError} onError={showError} />
                </Inline>
              </Inline>
              {visibleMetrics.length ? (
                <Inline gap={8} wrap>
                  {visibleMetrics.map((key) => (
                    <StatusBadge key={key} tone="default">{t(`tactics.metric.${key}`, { value: state?.facts?.[key] })}</StatusBadge>
                  ))}
                </Inline>
              ) : !checkingMatch && <Text>{t("tactics.noFacts")}</Text>}
              {state?.advice?.length ? (
                <Stack gap={6}>
                  <Text>{t("tactics.advice", { round: state.advice_round })}</Text>
                  {state.advice.map((advice, index) => (
                    <Stack key={index} gap={2}>
                      <Text>{advice.next}</Text>
                      {advice.reason && <Text>{advice.reason}</Text>}
                      {advice.recheck && <Text>{advice.recheck}</Text>}
                    </Stack>
                  ))}
                </Stack>
              ) : null}
            </Stack>
          </Card>
        )}
        {findLineups && (
          <Card>
            <Stack gap={12}>
              <Heading>{t("tactics.lineups")}</Heading>
              <Inline gap={8} wrap>
                {!checkingMatch && (
                  <ActionButton action={findLineups} values={{ mode: "fit" }} tone="primary" onResult={clearError} onError={showError}>
                    {t("tactics.fit")}
                  </ActionButton>
                )}
                <ActionButton action={findLineups} values={{ mode: "browse" }} onResult={clearError} onError={showError}>
                  {t("tactics.browse")}
                </ActionButton>
              </Inline>
              {lineups?.status === "ok" ? (
                <>
                  <Text>{t(lineups.mode === "fit" ? "tactics.fitBasis" : "tactics.guideBasis")}</Text>
                  {lineups.season && <Text>{t("tactics.guideVersion", { season: lineups.season, version: lineups.version })}</Text>}
                  {lineups.stale && <Alert tone="warning" message={t("tactics.cache")} />}
                  {lineups.entries.map((lineup) => <LineupCard key={lineup.lineup_id} lineup={lineup} t={t} />)}
                </>
              ) : lineups ? (
                <Text>{t(`tactics.lineupStatus.${lineups.status}`)}</Text>
              ) : !state?.has_lineup_facts && !checkingMatch ? (
                <Text>{t("tactics.lineupStatus.needs_board")}</Text>
              ) : null}
            </Stack>
          </Card>
        )}
        {loadEquipment && !checkingMatch && (
          <EquipmentCard action={loadEquipment} result={state?.equipment} t={t} onResult={clearError} onError={showError} />
        )}
        {reportOutcome && !checkingMatch && (
          <Card>
            <Stack gap={10}>
              <Heading>{t("tactics.cheers")}</Heading>
              <Inline gap={8} wrap>
                {outcomes.map((outcome) => (
                  <ActionButton
                    key={outcome}
                    action={reportOutcome}
                    values={{ outcome }}
                    tone={reaction?.outcome === outcome ? "primary" : "default"}
                    onResult={clearError}
                    onError={showError}
                  >
                    {t(`tactics.outcome.${outcome}`)}
                  </ActionButton>
                ))}
              </Inline>
              {reaction && (
                <>
                  {reaction.round && <Text>{t("tactics.reactionRound", { round: reaction.round })}</Text>}
                  <Text>{t(
                    reactionWasSubmitted ? "tactics.responseSubmitted" : "tactics.responseNotSubmitted",
                    { role },
                  )}</Text>
                  {askReaction && (
                    <Inline gap={8} align="center" wrap>
                      <ActionButton
                        action={askReaction}
                        values={{}}
                        onResult={() => { clearError(); void props.api.refresh() }}
                        onError={showError}
                      >
                        {t("tactics.askAgain", { role })}
                      </ActionButton>
                    </Inline>
                  )}
                </>
              )}
            </Stack>
          </Card>
        )}
        {error && <Alert tone="danger" message={error} />}
      </Stack>
    </Page>
  )
}
