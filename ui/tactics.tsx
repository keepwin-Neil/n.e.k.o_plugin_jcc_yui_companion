import { ActionButton, Alert, Button, Card, FileDownload, Heading, Inline, Page, RefreshButton, Stack, StatusBadge, Text, useEffect, useState } from "@neko/plugin-ui"
import type { PluginSurfaceProps } from "@neko/plugin-ui"

const metrics = ["round", "health", "gold", "level"] as const
const outcomes = ["battle_win", "battle_loss", "match_win", "match_loss"] as const
const searchCategories = ["auto", "hero", "trait", "equipment", "augment"] as const

type Metric = typeof metrics[number]
type Outcome = typeof outcomes[number]
type DisplayMode = "normal" | "focus" | "fullscreen"
const sections = ["match", "lineup", "equipment", "matchup", "videos", "library"] as const
type Section = typeof sections[number]
type LineupPath = "fit" | "search" | "browse"
type BoardUnit = { hero: string; carry: boolean; items: string[]; row: number; col: number }
type Lineup = {
  name: string
  lineup_id: string
  units: string[]
  carries: { hero: string; form?: string; items: string[] }[]
  board?: BoardUnit[]
  fit?: {
    matching_units: string[]
    missing_units?: string[]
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
  mode: "fit" | "browse" | "search"
  query?: string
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
  search?: SearchResult | null
  catalogue?: CatalogueStatus
  catalogue_refresh?: { status: "refreshing" | "current" | "stale" | "unavailable"; version?: string } | null
  target_lineup?: { lineup: Lineup; progress: { have: string[]; missing: string[] } | null } | null
  lineup_question?: { lineup_id: string; name: string; question: string; submitted: boolean } | null
  videos?: VideoResult | null
  matchup?: Matchup | null
}
type Video = {
  title: string
  author: string
  url: string
  duration: string
  plays: number | null
  published: string
  description: string
}
type VideoResult = {
  status: "ok" | "not_found" | "unavailable" | "query_required"
  keyword?: string
  search_url?: string
  videos?: Video[]
}
type Matchup = {
  status: "ok" | "placeholder" | "needs_board" | "unavailable"
  placeholder: boolean
  source?: string
  version?: string
  updated_at?: string
  message?: string
  opponents?: { player?: string; lineup?: string; carry?: string; threat?: number; counters?: string[]; positioning?: string }[]
  items?: { item: string; target?: string; fit?: number; strength?: number; state: "worn" | "ready" | "craft" | "suggested"; reason?: string }[]
  crafts?: { components: string[]; item: string; target?: string; score?: number; reason?: string }[]
  augments?: { name: string; tier?: string; strength?: number; synergy?: number; reason?: string }[]
  streak?: { kind: "win" | "loss"; count: number; source?: string }
  carousel?: { hero: string; item?: string; score?: number; reason?: string }[]
  needs?: { kind: "unit" | "item" | "trait" | "level" | "gold"; label: string; priority?: number; detail?: string }[]
  units?: { hero: string; star?: number; stats?: Record<string, string | number>; note?: string }[]
}
type Translate = PluginSurfaceProps<TacticsState>["t"]
type SearchCategory = typeof searchCategories[number]
type SearchEntry = {
  type: string
  name: string
  cost?: number | string
  traits?: string[]
  ability?: string
  effect?: string
  stats?: string
  equipment_type?: string
  recipe?: string[]
  rarity?: string
  thresholds?: string
  tier_effects?: { tier: number; effect: string }[]
  reference_url?: string
}
type SearchResult = {
  query: string
  category: SearchCategory
  status?: string
  message?: string
  season?: string
  version?: string
  version_checked_at?: string
  stale?: boolean
  entries: SearchEntry[]
  unavailable_categories?: string[]
}
type CatalogueStatus = {
  season: string
  version: string
  checked_at: string
  stale: boolean
  issues: { resource: string; status: string }[]
} | null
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

const fieldStyle = {
  display: "block", width: "100%", padding: "6px 8px", borderRadius: 6,
  border: "1px solid currentColor", background: "transparent", color: "inherit",
}

function SearchEntryCard({ entry, t }: { entry: SearchEntry; t: Translate; key?: string }) {
  return (
    <Card>
      <Stack gap={6}>
        <Inline gap={8} wrap align="center">
          <Heading>{entry.name}</Heading>
          <StatusBadge tone="default">{entry.type}</StatusBadge>
          {entry.cost != null && <StatusBadge tone="default">{t("tactics.entryCost", { value: entry.cost })}</StatusBadge>}
          {entry.rarity && <StatusBadge tone="default">{t("tactics.entryRarity", { value: entry.rarity })}</StatusBadge>}
        </Inline>
        {!!entry.traits?.length && <Text>{t("tactics.entryTraits", { value: entry.traits.join(" · ") })}</Text>}
        {entry.ability && <Text>{t("tactics.entryAbility", { value: entry.ability })}</Text>}
        {!!entry.recipe?.length && <Text>{t("tactics.entryRecipe", { value: entry.recipe.join(" + ") })}</Text>}
        {entry.stats && <Text>{entry.stats}</Text>}
        {entry.thresholds && <Text>{t("tactics.entryThresholds", { value: entry.thresholds })}</Text>}
        {entry.tier_effects?.length
          ? entry.tier_effects.map(({ tier, effect }) => (
            <Text key={tier}>{t("tactics.entryTier", { tier, effect })}</Text>
          ))
          : entry.effect && <Text>{entry.effect}</Text>}
        {entry.reference_url && <Text>{entry.reference_url}</Text>}
      </Stack>
    </Card>
  )
}

function SearchCard({ action, result, role, t, onResult, onError }: {
  action: EquipmentAction
  result?: SearchResult | null
  role: string
  t: Translate
  onResult: () => void
  onError: (problem: Error) => void
}) {
  const [query, setQuery] = useState("")
  const [category, setCategory] = useState<SearchCategory>("auto")
  const trimmed = query.trim()
  return (
    <Card>
      <Stack gap={10}>
        <Heading>{t("tactics.search")}</Heading>
        <Text>{t("tactics.searchHint", { role })}</Text>
        <Inline gap={12} wrap align="end">
          <label>
            {t("tactics.searchQuery")}
            <input value={query} onChange={(event) => setQuery(event.currentTarget.value)} maxLength={60} style={fieldStyle} />
          </label>
          <label>
            {t("tactics.searchCategory")}
            <select value={category} onChange={(event) => setCategory(event.currentTarget.value as SearchCategory)} style={fieldStyle}>
              {searchCategories.map((option) => (
                <option key={option} value={option}>{t(`tactics.searchCategoryOption.${option}`)}</option>
              ))}
            </select>
          </label>
          <ActionButton action={action} values={{ query: trimmed, category }} tone="primary" onResult={onResult} onError={onError}>
            {t("tactics.searchRun")}
          </ActionButton>
        </Inline>
        {result && (
          <>
            {result.season && (
              <Text>{t("tactics.searchSource", {
                season: result.season, version: result.version ?? "", checked: result.version_checked_at ?? "",
              })}</Text>
            )}
            {result.stale && <Alert tone="warning" message={t("tactics.searchCache")} />}
            {!!result.unavailable_categories?.length && (
              <Text>{t("tactics.searchMissing", { categories: result.unavailable_categories.join(" · ") })}</Text>
            )}
            {result.entries.length
              ? result.entries.map((entry, index) => <SearchEntryCard key={`${entry.type}-${entry.name}-${index}`} entry={entry} t={t} />)
              : result.status && result.status !== "ok" && (
                <Text>{t(`tactics.searchStatus.${result.status}`, { query: result.query, defaultValue: result.message ?? "" })}</Text>
              )}
          </>
        )}
      </Stack>
    </Card>
  )
}

function CatalogueCard({ action, status, refresh, t, onResult, onError }: {
  action?: EquipmentAction
  status?: CatalogueStatus
  refresh?: TacticsState["catalogue_refresh"]
  t: Translate
  onResult: () => void
  onError: (problem: Error) => void
}) {
  return (
    <Card>
      <Stack gap={8}>
        <Inline gap={10} wrap align="center" justify="space-between">
          <Heading>{t("tactics.catalogue")}</Heading>
          {action && (
            <ActionButton action={action} values={{}} onResult={onResult} onError={onError}>
              {t("tactics.refreshCatalogue")}
            </ActionButton>
          )}
        </Inline>
        {status
          ? <Text>{t("tactics.catalogueStatus", { season: status.season, version: status.version, checked: status.checked_at })}</Text>
          : <Text>{t("tactics.catalogueChecking")}</Text>}
        {status?.stale && <Alert tone="warning" message={t("tactics.catalogueStale")} />}
        {!!status?.issues?.length && (
          <Text>{t("tactics.catalogueIssues", { resources: status.issues.map(({ resource }) => resource).join(" · ") })}</Text>
        )}
        {refresh && <Text>{t(`tactics.catalogueRefresh.${refresh.status}`)}</Text>}
      </Stack>
    </Card>
  )
}

const theme = {
  accent: "linear-gradient(135deg, #8b5cf6 0%, #ec4899 100%)",
  accentSoft: "linear-gradient(135deg, rgba(139,92,246,0.16) 0%, rgba(236,72,153,0.12) 100%)",
  gold: "linear-gradient(135deg, #fbbf24 0%, #f59e0b 100%)",
  line: "rgba(127,127,127,0.22)",
  muted: "rgba(127,127,127,0.12)",
  good: "#22c55e",
  warn: "#f59e0b",
  bad: "#ef4444",
}
const sectionIcons: Record<Section, string> = {
  match: "🎯", lineup: "🧩", equipment: "🗡️", matchup: "⚔️", videos: "📺", library: "📚",
}
const needIcons: Record<string, string> = { unit: "♟️", item: "🛡️", trait: "🔗", level: "⬆️", gold: "🪙" }

function scoreColor(value: number) {
  return value >= 75 ? theme.good : value >= 50 ? theme.warn : theme.bad
}

function Pane({ icon, title, extra, children }: { icon: string; title: string; extra?: any; children?: any }) {
  return (
    <div style={{
      border: `1px solid ${theme.line}`, borderRadius: 14, padding: 14,
      background: "rgba(127,127,127,0.04)", boxShadow: "0 1px 2px rgba(0,0,0,0.06)",
    }}>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap", marginBottom: 10 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8, fontWeight: 700, fontSize: 15 }}>
          <span style={{
            width: 28, height: 28, borderRadius: 8, display: "inline-flex", alignItems: "center", justifyContent: "center",
            background: theme.accentSoft, fontSize: 15,
          }}>{icon}</span>
          {title}
        </div>
        {extra}
      </div>
      <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>{children}</div>
    </div>
  )
}

function TileGrid({ children }: { children?: any }) {
  return <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(230px, 1fr))", gap: 10 }}>{children}</div>
}

function Tile({ children, highlight }: { children?: any; highlight?: boolean; key?: any }) {
  return (
    <div style={{
      borderRadius: 12, padding: 10, display: "flex", flexDirection: "column", gap: 6,
      border: highlight ? "1px solid rgba(236,72,153,0.55)" : `1px solid ${theme.line}`,
      background: highlight ? theme.accentSoft : "transparent",
    }}>{children}</div>
  )
}

function Chip({ children, tone }: { children?: any; tone?: "accent" | "gold" | "good" | "bad" | "plain"; key?: any }) {
  const backgrounds = {
    accent: theme.accent, gold: theme.gold, good: theme.good, bad: theme.bad, plain: theme.muted,
  }
  const solid = tone && tone !== "plain"
  return (
    <span style={{
      display: "inline-flex", alignItems: "center", gap: 4, padding: "2px 9px", borderRadius: 999, fontSize: 12,
      fontWeight: 600, background: backgrounds[tone ?? "plain"], color: solid ? "#fff" : "inherit", whiteSpace: "nowrap",
    }}>{children}</span>
  )
}

function Stars({ count }: { count?: number }) {
  if (!count) return null
  return <span style={{ color: "#f59e0b", letterSpacing: 1 }}>{"★".repeat(count)}</span>
}

function ScoreBar({ label, value }: { label: string; value?: number }) {
  if (value == null) return null
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
      <span style={{ minWidth: 56, fontSize: 12, opacity: 0.8 }}>{label}</span>
      <div style={{ flex: 1, height: 7, borderRadius: 999, background: theme.muted, overflow: "hidden" }}>
        <div style={{ width: `${value}%`, height: "100%", borderRadius: 999, background: scoreColor(value), transition: "width .3s" }} />
      </div>
      <span style={{ minWidth: 26, fontSize: 12, fontWeight: 700, textAlign: "right", color: scoreColor(value) }}>{value}</span>
    </div>
  )
}

function TabBar({ options, current, t, onSelect }: {
  options: readonly Section[]
  current: Section
  t: Translate
  onSelect: (section: Section) => void
}) {
  return (
    <div style={{ display: "flex", gap: 6, flexWrap: "wrap", padding: 4, borderRadius: 14, background: theme.muted }}>
      {options.map((option) => {
        const active = option === current
        return (
          <button
            key={option}
            type="button"
            onClick={() => onSelect(option)}
            style={{
              border: "none", cursor: "pointer", borderRadius: 10, padding: "7px 13px", fontSize: 13, fontWeight: 600,
              background: active ? theme.accent : "transparent", color: active ? "#fff" : "inherit",
              boxShadow: active ? "0 2px 8px rgba(236,72,153,0.35)" : "none",
            }}
          >
            {sectionIcons[option]} {t(`tactics.section.${option}`)}
          </button>
        )
      })}
    </div>
  )
}

function HeroHeader({ state, role, t, extra }: { state?: TacticsState | null; role: string; t: Translate; extra?: any }) {
  const facts = state?.facts ?? {}
  const streak = state?.matchup?.streak
  const target = state?.target_lineup
  const checking = state?.match_needs_confirmation === true
  return (
    <div style={{ borderRadius: 18, padding: 16, background: theme.accent, color: "#fff", boxShadow: "0 6px 20px rgba(139,92,246,0.3)" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
        <div>
          <div style={{ fontSize: 12, opacity: 0.85 }}>{t("tactics.heroCompanion", { role })}</div>
          <div style={{ fontSize: 18, fontWeight: 800 }}>
            {target ? t("tactics.heroTarget", { name: target.lineup.name }) : t("tactics.heroNoTarget")}
          </div>
        </div>
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
          {streak && (
            <span style={{ padding: "3px 10px", borderRadius: 999, fontSize: 12, fontWeight: 700, background: "rgba(255,255,255,0.22)" }}>
              {t(`tactics.streak.${streak.kind}`, { count: streak.count })}
            </span>
          )}
          {extra}
        </div>
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(4, minmax(0, 1fr))", gap: 8, marginTop: 12 }}>
        {metrics.map((key) => (
          <div key={key} style={{ borderRadius: 12, padding: "8px 10px", background: "rgba(255,255,255,0.16)" }}>
            <div style={{ fontSize: 11, opacity: 0.85 }}>{t(`tactics.metricLabel.${key}`)}</div>
            <div style={{ fontSize: 20, fontWeight: 800 }}>{!checking && facts[key] != null ? String(facts[key]) : "—"}</div>
          </div>
        ))}
      </div>
    </div>
  )
}

function NeedsPane({ result, t }: { result?: Matchup | null; t: Translate }) {
  if (!result?.needs?.length) return null
  return (
    <Pane icon="📋" title={t("tactics.needs")} extra={result.placeholder ? <Chip>{t("tactics.sample")}</Chip> : undefined}>
      {result.needs.map((need, index) => (
        <div key={index} style={{ display: "flex", flexDirection: "column", gap: 4 }}>
          <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
            <span>{needIcons[need.kind] ?? "•"}</span>
            <span style={{ fontWeight: 600 }}>{need.label}</span>
          </div>
          <ScoreBar label={t("tactics.scorePriority")} value={need.priority} />
          {need.detail && <span style={{ fontSize: 12, opacity: 0.8 }}>{need.detail}</span>}
        </div>
      ))}
    </Pane>
  )
}

function CarouselPane({ result, t }: { result?: Matchup | null; t: Translate }) {
  if (!result?.carousel?.length) return null
  return (
    <Pane icon="🎠" title={t("tactics.carousel")} extra={result.placeholder ? <Chip>{t("tactics.sample")}</Chip> : undefined}>
      <TileGrid>
        {result.carousel.map((pick, index) => (
          <Tile key={index} highlight={index === 0}>
            <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
              {index === 0 && <Chip tone="accent">{t("tactics.carouselBest")}</Chip>}
              <span style={{ fontWeight: 700 }}>{pick.hero}</span>
              {pick.item && <Chip>{pick.item}</Chip>}
            </div>
            <ScoreBar label={t("tactics.scoreValue")} value={pick.score} />
            {pick.reason && <span style={{ fontSize: 12, opacity: 0.8 }}>{pick.reason}</span>}
          </Tile>
        ))}
      </TileGrid>
    </Pane>
  )
}

function UnitStatsPane({ result, t }: { result?: Matchup | null; t: Translate }) {
  if (!result?.units?.length) return null
  return (
    <Pane icon="📊" title={t("tactics.unitStats")} extra={result.placeholder ? <Chip>{t("tactics.sample")}</Chip> : undefined}>
      <TileGrid>
        {result.units.map((unit, index) => (
          <Tile key={index}>
            <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
              <span style={{ fontWeight: 700 }}>{unit.hero}</span>
              <Stars count={unit.star} />
            </div>
            {unit.stats && (
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "2px 10px", fontSize: 12 }}>
                {Object.entries(unit.stats).map(([name, value]) => (
                  <div key={name} style={{ display: "flex", justifyContent: "space-between", gap: 6 }}>
                    <span style={{ opacity: 0.75 }}>{name}</span>
                    <span style={{ fontWeight: 700 }}>{String(value)}</span>
                  </div>
                ))}
              </div>
            )}
            {unit.note && <span style={{ fontSize: 12, opacity: 0.8 }}>{unit.note}</span>}
          </Tile>
        ))}
      </TileGrid>
    </Pane>
  )
}

const boardRows = [0, 1, 2, 3]
const boardColumns = [0, 1, 2, 3, 4, 5, 6]

function BoardGrid({ units, t }: { units: BoardUnit[]; t: Translate }) {
  const [flipped, setFlipped] = useState(false)
  const rows = flipped ? [...boardRows].reverse() : boardRows
  const cell = (row: number, col: number) => units.find((unit) => unit.row === row && unit.col === col)
  const hex = "polygon(50% 0%, 100% 25%, 100% 75%, 50% 100%, 0% 75%, 0% 25%)"
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
        <span style={{ fontSize: 12, opacity: 0.75 }}>{t("tactics.boardHint")}</span>
        <Button onClick={() => setFlipped(!flipped)}>{t("tactics.boardFlip")}</Button>
      </div>
      <div style={{
        display: "flex", flexDirection: "column", alignItems: "center", padding: "10px 6px", borderRadius: 12,
        background: "linear-gradient(180deg, rgba(139,92,246,0.10), rgba(236,72,153,0.06))",
      }}>
        {rows.map((row, index) => (
          <div key={row} style={{ display: "flex", gap: 4, marginTop: index ? -9 : 0, transform: row % 2 ? "translateX(25px)" : "none" }}>
            {boardColumns.map((col) => {
              const unit = cell(row, col)
              return (
                <div
                  key={col}
                  title={unit ? [unit.hero, ...unit.items].join(" · ") : ""}
                  style={{
                    width: 46, height: 52, clipPath: hex, display: "flex", alignItems: "center", justifyContent: "center",
                    background: unit?.carry ? theme.gold : unit ? theme.accent : "rgba(127,127,127,0.18)",
                    color: unit ? "#fff" : "inherit",
                  }}
                >
                  <span style={{
                    fontSize: 10, lineHeight: "12px", fontWeight: 700, textAlign: "center", padding: "0 4px",
                    overflow: "hidden", maxHeight: 36, textShadow: unit ? "0 1px 2px rgba(0,0,0,0.35)" : "none",
                  }}>
                    {unit?.hero ?? ""}
                  </span>
                </div>
              )
            })}
          </div>
        ))}
      </div>
      <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
        <Chip tone="gold">{t("tactics.boardCarry")}</Chip>
        {units.filter((unit) => unit.carry && unit.items.length).map((unit) => (
          <Chip key={unit.hero}>{unit.hero}：{unit.items.join(" · ")}</Chip>
        ))}
      </div>
    </div>
  )
}

type LineupActions = {
  pick?: EquipmentAction
  ask?: EquipmentAction
  videos?: EquipmentAction
}

function LineupCard({ lineup, t, actions, targeted, onResult, onError, onVideos }: {
  lineup: Lineup
  t: Translate
  actions: LineupActions
  targeted: boolean
  onResult: () => void
  onError: (problem: Error) => void
  onVideos: () => void
  key?: string
}) {
  const fit = lineup.fit
  const matchedCarry = [fit?.carry_form, fit?.carry].filter(Boolean).join(" ")
  return (
    <Pane icon={targeted ? "⭐" : "🧩"} title={lineup.name} extra={targeted ? <Chip tone="accent">{t("tactics.targeted")}</Chip> : undefined}>
      <Stack gap={8}>
        {lineup.board?.length ? <BoardGrid units={lineup.board} t={t} /> : null}
        {lineup.units.length > 0 && <Text>{t("tactics.roster", { units: lineup.units.join(" · ") })}</Text>}
        {fit && fit.matching_units.length > 0 && (
          <Text>{t("tactics.inHand", { units: fit.matching_units.join(" · ") })}</Text>
        )}
        {fit?.missing_units && fit.missing_units.length > 0 && (
          <Text>{t("tactics.missingUnits", { units: fit.missing_units.join(" · ") })}</Text>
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
        <Inline gap={8} wrap>
          {actions.pick && !targeted && (
            <ActionButton action={actions.pick} values={{ lineup_id: lineup.lineup_id }} tone="primary" onResult={onResult} onError={onError}>
              {t("tactics.pickLineup")}
            </ActionButton>
          )}
          {actions.ask && (
            <ActionButton action={actions.ask} values={{ lineup_id: lineup.lineup_id }} onResult={onResult} onError={onError}>
              {t("tactics.askLineupDefault")}
            </ActionButton>
          )}
          {actions.videos && (
            <ActionButton
              action={actions.videos}
              values={{ query: lineup.name.slice(0, 30) }}
              onResult={() => { onResult(); onVideos() }}
              onError={onError}
            >
              {t("tactics.findVideos")}
            </ActionButton>
          )}
        </Inline>
      </Stack>
    </Pane>
  )
}

function TargetLineupCard({ target, question, actions, role, t, onResult, onError }: {
  target: NonNullable<TacticsState["target_lineup"]>
  question?: TacticsState["lineup_question"]
  actions: LineupActions
  role: string
  t: Translate
  onResult: () => void
  onError: (problem: Error) => void
}) {
  const [text, setText] = useState("")
  const { lineup, progress } = target
  const total = lineup.units.length
  return (
    <Pane
      icon="⭐"
      title={t("tactics.targetTitle", { name: lineup.name })}
      extra={actions.pick && (
        <ActionButton action={actions.pick} values={{ lineup_id: "" }} onResult={onResult} onError={onError}>
          {t("tactics.clearTarget")}
        </ActionButton>
      )}
    >
      <Stack gap={8}>
        {progress ? (
          <>
            <ScoreBar label={t("tactics.targetProgress", { have: progress.have.length, total })} value={total ? Math.round(100 * progress.have.length / total) : 0} />
            {progress.missing.length > 0 && <Text>{t("tactics.missingUnits", { units: progress.missing.join(" · ") })}</Text>}
          </>
        ) : <Text>{t("tactics.targetNoBoard")}</Text>}
        {actions.ask && (
          <Inline gap={8} wrap align="end">
            <label style={{ flex: 1, minWidth: 180 }}>
              {t("tactics.askLineupLabel", { role })}
              <input
                value={text}
                onChange={(event) => setText(event.currentTarget.value)}
                maxLength={80}
                placeholder={t("tactics.askLineupPlaceholder")}
                style={fieldStyle}
              />
            </label>
            <ActionButton
              action={actions.ask}
              values={{ lineup_id: lineup.lineup_id, question: text.trim() }}
              tone="primary"
              onResult={() => { setText(""); onResult() }}
              onError={onError}
            >
              {t("tactics.askLineupSend", { role })}
            </ActionButton>
          </Inline>
        )}
        {question && question.lineup_id === lineup.lineup_id && (
          <Text>{t(question.submitted ? "tactics.askLineupSubmitted" : "tactics.askLineupNotSubmitted", { role })}</Text>
        )}
      </Stack>
    </Pane>
  )
}

function LineupSection({ state, find, actions, role, t, onResult, onError, onVideos }: {
  state?: TacticsState | null
  find: EquipmentAction
  actions: LineupActions
  role: string
  t: Translate
  onResult: () => void
  onError: (problem: Error) => void
  onVideos: () => void
}) {
  const lineups = state?.lineups
  const checkingMatch = state?.match_needs_confirmation === true
  const [path, setPath] = useState<LineupPath | null>(lineups?.mode ?? null)
  const [query, setQuery] = useState(lineups?.query ?? "")
  const target = state?.target_lineup
  const paths: LineupPath[] = checkingMatch ? ["search", "browse"] : ["fit", "search", "browse"]
  return (
    <Stack gap={12}>
      {target && (
        <TargetLineupCard target={target} question={state?.lineup_question} actions={actions} role={role} t={t} onResult={onResult} onError={onError} />
      )}
      <Pane icon="💬" title={t("tactics.consultTitle")}>
        <Stack gap={10}>
          <Text>{t("tactics.consultStep1")}</Text>
          <Inline gap={8} wrap>
            {paths.map((option) => (
              <Button key={option} tone={path === option ? "success" : "default"} onClick={() => setPath(option)}>
                {t(`tactics.consultPath.${option}`)}
              </Button>
            ))}
          </Inline>
          {path === "fit" && (
            <Stack gap={6}>
              <Text>{state?.has_lineup_facts ? t("tactics.fitBasis") : t("tactics.lineupStatus.needs_board")}</Text>
              <Inline gap={8}>
                <ActionButton action={find} values={{ mode: "fit" }} tone="primary" onResult={onResult} onError={onError}>
                  {t("tactics.fit")}
                </ActionButton>
              </Inline>
            </Stack>
          )}
          {path === "search" && (
            <Inline gap={8} wrap align="end">
              <label style={{ flex: 1, minWidth: 180 }}>
                {t("tactics.consultQuery")}
                <input value={query} onChange={(event) => setQuery(event.currentTarget.value)} maxLength={30} style={fieldStyle} />
              </label>
              <ActionButton action={find} values={{ mode: "search", query: query.trim() }} tone="primary" onResult={onResult} onError={onError}>
                {t("tactics.consultSearch")}
              </ActionButton>
            </Inline>
          )}
          {path === "browse" && (
            <Inline gap={8}>
              <ActionButton action={find} values={{ mode: "browse" }} tone="primary" onResult={onResult} onError={onError}>
                {t("tactics.browse")}
              </ActionButton>
            </Inline>
          )}
        </Stack>
      </Pane>
      {lineups?.status === "ok" ? (
        <>
          <Text>{t("tactics.consultStep2")}</Text>
          {lineups.season && <Text>{t("tactics.guideVersion", { season: lineups.season, version: lineups.version })}</Text>}
          {lineups.stale && <Alert tone="warning" message={t("tactics.cache")} />}
          {lineups.entries.map((lineup) => (
            <LineupCard
              key={lineup.lineup_id}
              lineup={lineup}
              t={t}
              actions={actions}
              targeted={target?.lineup.lineup_id === lineup.lineup_id}
              onResult={onResult}
              onError={onError}
              onVideos={onVideos}
            />
          ))}
        </>
      ) : lineups ? (
        <Text>{t(`tactics.lineupStatus.${lineups.status}`)}</Text>
      ) : null}
    </Stack>
  )
}

function MatchupSection({ result, action, checkingMatch, t, onResult, onError }: {
  result?: Matchup | null
  action?: EquipmentAction
  checkingMatch: boolean
  t: Translate
  onResult: () => void
  onError: (problem: Error) => void
}) {
  const sample = result?.placeholder ? <Chip>{t("tactics.sample")}</Chip> : undefined
  return (
    <Stack gap={12}>
      <Pane
        icon="⚔️"
        title={t("tactics.matchup")}
        extra={action && !checkingMatch && (
          <ActionButton action={action} values={{}} tone="primary" onResult={onResult} onError={onError}>
            {t("tactics.matchupLoad")}
          </ActionButton>
        )}
      >
        <span style={{ fontSize: 13, opacity: 0.8 }}>{t("tactics.matchupHint")}</span>
        {result?.placeholder && <Alert tone="info" message={t("tactics.matchupPlaceholder")} />}
        {result?.message && <Text>{result.message}</Text>}
        {result && (result.source || result.version) && (
          <span style={{ fontSize: 12, opacity: 0.7 }}>
            {t("tactics.matchupSource", { source: result.source ?? "", version: result.version ?? "", updated: result.updated_at ?? "" })}
          </span>
        )}
        {result && !["ok", "placeholder"].includes(result.status) && <Text>{t(`tactics.matchupStatus.${result.status}`)}</Text>}
      </Pane>
      {!!result?.opponents?.length && (
        <Pane icon="👁️" title={t("tactics.matchupOpponents")} extra={sample}>
          <TileGrid>
            {result.opponents.map((opponent, index) => (
              <Tile key={index} highlight={(opponent.threat ?? 0) >= 75}>
                <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
                  <span style={{ fontWeight: 700 }}>{opponent.player}</span>
                  {opponent.lineup && <Chip>{opponent.lineup}</Chip>}
                </div>
                {opponent.carry && <span style={{ fontSize: 12 }}>{t("tactics.matchupCarry", { hero: opponent.carry })}</span>}
                <ScoreBar label={t("tactics.scoreThreat")} value={opponent.threat} />
                {!!opponent.counters?.length && (
                  <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
                    {opponent.counters.map((counter) => <Chip key={counter} tone="good">{counter}</Chip>)}
                  </div>
                )}
                {opponent.positioning && <span style={{ fontSize: 12, opacity: 0.8 }}>{opponent.positioning}</span>}
              </Tile>
            ))}
          </TileGrid>
        </Pane>
      )}
      {!!result?.items?.length && (
        <Pane icon="🛡️" title={t("tactics.matchupItems")} extra={sample}>
          <TileGrid>
            {result.items.map((item, index) => (
              <Tile key={index}>
                <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
                  <span style={{ fontWeight: 700 }}>{item.item}</span>
                  <Chip tone={item.state === "worn" || item.state === "ready" ? "good" : item.state === "craft" ? "accent" : "plain"}>
                    {t(`tactics.itemState.${item.state}`)}
                  </Chip>
                </div>
                {item.target && <span style={{ fontSize: 12 }}>{t("tactics.itemTarget", { hero: item.target })}</span>}
                <ScoreBar label={t("tactics.scoreFit")} value={item.fit} />
                <ScoreBar label={t("tactics.scoreStrength")} value={item.strength} />
                {item.reason && <span style={{ fontSize: 12, opacity: 0.8 }}>{item.reason}</span>}
              </Tile>
            ))}
          </TileGrid>
        </Pane>
      )}
      {!!result?.crafts?.length && (
        <Pane icon="⚒️" title={t("tactics.matchupCrafts")} extra={sample}>
          {result.crafts.map((craft, index) => (
            <Tile key={index}>
              <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
                {craft.components.map((part, partIndex) => <Chip key={partIndex}>{part}</Chip>)}
                <span>→</span>
                <span style={{ fontWeight: 700 }}>{craft.item}</span>
                {craft.target && <span style={{ fontSize: 12, opacity: 0.8 }}>{t("tactics.itemTarget", { hero: craft.target })}</span>}
              </div>
              <ScoreBar label={t("tactics.scoreValue")} value={craft.score} />
              {craft.reason && <span style={{ fontSize: 12, opacity: 0.8 }}>{craft.reason}</span>}
            </Tile>
          ))}
        </Pane>
      )}
      {!!result?.augments?.length && (
        <Pane icon="💠" title={t("tactics.matchupAugments")} extra={sample}>
          <TileGrid>
            {result.augments.map((augment, index) => (
              <Tile key={index}>
                <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
                  <span style={{ fontWeight: 700 }}>{augment.name}</span>
                  {augment.tier && <Chip tone={augment.tier.includes("彩") ? "accent" : augment.tier.includes("金") ? "gold" : "plain"}>{augment.tier}</Chip>}
                </div>
                <ScoreBar label={t("tactics.scoreStrength")} value={augment.strength} />
                <ScoreBar label={t("tactics.scoreSynergy")} value={augment.synergy} />
                {augment.reason && <span style={{ fontSize: 12, opacity: 0.8 }}>{augment.reason}</span>}
              </Tile>
            ))}
          </TileGrid>
        </Pane>
      )}
      <UnitStatsPane result={result} t={t} />
    </Stack>
  )
}

function VideoSection({ result, action, suggestion, t, onResult, onError }: {
  result?: VideoResult | null
  action: EquipmentAction
  suggestion: string
  t: Translate
  onResult: () => void
  onError: (problem: Error) => void
}) {
  const [query, setQuery] = useState("")
  const value = query.trim() || suggestion
  return (
    <Stack gap={12}>
      <Pane icon="📺" title={t("tactics.videos")}>
        <Stack gap={8}>
          <Text>{t("tactics.videosHint")}</Text>
          <Inline gap={8} wrap align="end">
            <label style={{ flex: 1, minWidth: 180 }}>
              {t("tactics.videosQuery")}
              <input
                value={query}
                onChange={(event) => setQuery(event.currentTarget.value)}
                maxLength={40}
                placeholder={suggestion}
                style={fieldStyle}
              />
            </label>
            <ActionButton action={action} values={{ query: value }} tone="primary" onResult={onResult} onError={onError}>
              {t("tactics.videosRun")}
            </ActionButton>
          </Inline>
          {result?.keyword && <Text>{t("tactics.videosKeyword", { keyword: result.keyword })}</Text>}
          {result?.status === "unavailable" && <Alert tone="warning" message={t("tactics.videosUnavailable")} />}
          {result?.status === "not_found" && <Text>{t("tactics.videosNotFound")}</Text>}
          {result?.search_url && (
            <Inline gap={8}>
              <FileDownload href={result.search_url} label={t("tactics.videosOpenSearch")} tone="default" />
            </Inline>
          )}
        </Stack>
      </Pane>
      {result?.videos?.map((video) => (
        <Tile key={video.url}>
          <Stack gap={4}>
            <span style={{ fontWeight: 700, fontSize: 14 }}>▶ {video.title}</span>
            <Text>{[
              video.author && t("tactics.videoAuthor", { name: video.author }),
              video.duration,
              video.plays != null && t("tactics.videoPlays", { count: video.plays }),
              video.published,
            ].filter(Boolean).join(" · ")}</Text>
            {video.description && <Text>{video.description}</Text>}
            <Inline gap={8}>
              <FileDownload href={video.url} label={t("tactics.videoOpen")} tone="default" />
            </Inline>
          </Stack>
        </Tile>
      ))}
    </Stack>
  )
}

export default function Tactics(props: PluginSurfaceProps<TacticsState>) {
  const { actions, state, t } = props
  const [error, setError] = useState("")
  const [displayMode, setDisplayMode] = useState<DisplayMode>("normal")
  const [section, setSection] = useState<Section>("match")
  const findLineups = actions.find(({ id }) => id === "tactics_lineups")
  const loadEquipment = actions.find(({ id }) => id === "tactics_equipment")
  const reportOutcome = actions.find(({ id }) => id === "tactics_reaction")
  const askReaction = actions.find(({ id }) => id === "tactics_ask_reaction")
  const searchCatalogue = actions.find(({ id }) => id === "tactics_search")
  const refreshCatalogue = actions.find(({ id }) => id === "tactics_refresh_catalogue")
  const pickLineup = actions.find(({ id }) => id === "tactics_pick_lineup")
  const askLineup = actions.find(({ id }) => id === "tactics_ask_lineup")
  const findVideos = actions.find(({ id }) => id === "tactics_videos")
  const loadMatchup = actions.find(({ id }) => id === "tactics_matchup")
  const lineupActions: LineupActions = { pick: pickLineup, ask: askLineup, videos: findVideos }
  const enabled = Boolean(findLineups)
  const role = state?.role ?? "YUI"
  const showError = (problem: Error) => setError(problem.message || t("panel.actionFailed"))
  const clearError = () => setError("")
  const visibleMetrics = metrics.filter((key) => state?.facts?.[key] != null)
  const reaction = state?.reaction
  const reactionDelivery = state?.reaction_delivery
  const checkingMatch = state?.match_needs_confirmation === true
  const target = state?.target_lineup
  const reactionWasSubmitted = Boolean(
    reactionDelivery?.submitted
    && reactionDelivery.outcome === reaction?.outcome
    && reactionDelivery.persona === reaction?.persona
    && reactionDelivery.round === reaction?.round,
  )
  const available: Record<Section, boolean> = {
    match: enabled,
    lineup: Boolean(findLineups),
    equipment: Boolean(loadEquipment),
    matchup: Boolean(loadMatchup),
    videos: Boolean(findVideos),
    library: enabled,
  }
  const visibleSections = sections.filter((option) => available[option])
  const current = available[section] ? section : visibleSections[0]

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
      <Stack gap={14}>
        {!enabled && <Alert tone="warning" message={t("panel.startPlugin")} />}
        {checkingMatch && <Alert tone="info" message={t("tactics.confirmMatch")} />}
        {enabled && (
          <HeroHeader
            state={state}
            role={role}
            t={t}
            extra={(
              <>
                <Button tone={displayMode !== "normal" ? "success" : "default"} onClick={toggleFocusMode}>
                  {t(displayMode === "normal" ? "panel.openFocus" : "panel.exitFocus")}
                </Button>
                <RefreshButton label={t("panel.refresh")} onRefresh={clearError} onError={showError} />
              </>
            )}
          />
        )}
        {enabled && <TabBar options={visibleSections} current={current} t={t} onSelect={setSection} />}
        {error && <Alert tone="danger" message={error} />}
        {current === "match" && (
          <>
            {!visibleMetrics.length && !checkingMatch && <Text>{t("tactics.noFacts")}</Text>}
            {state?.advice?.length ? (
              <Pane icon="💡" title={t("tactics.advice", { round: state.advice_round })}>
                {state.advice.map((advice, index) => (
                  <div key={index} style={{ borderLeft: "3px solid #ec4899", paddingLeft: 10, display: "flex", flexDirection: "column", gap: 2 }}>
                    <span style={{ fontWeight: 600 }}>{advice.next}</span>
                    {advice.reason && <span style={{ fontSize: 12, opacity: 0.8 }}>{advice.reason}</span>}
                    {advice.recheck && <span style={{ fontSize: 12, opacity: 0.8 }}>{advice.recheck}</span>}
                  </div>
                ))}
              </Pane>
            ) : null}
            <NeedsPane result={state?.matchup} t={t} />
            <CarouselPane result={state?.matchup} t={t} />
            {target ? (
              <TargetLineupCard target={target} question={state?.lineup_question} actions={lineupActions} role={role} t={t} onResult={clearError} onError={showError} />
            ) : findLineups && (
              <Pane icon="🧩" title={t("tactics.noTarget")} extra={<Button tone="success" onClick={() => setSection("lineup")}>{t("tactics.goConsult")}</Button>} />
            )}
            {reportOutcome && !checkingMatch && (
              <Pane icon="🎉" title={t("tactics.cheers")}>
                <Stack gap={10}>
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
              </Pane>
            )}
          </>
        )}
        {current === "lineup" && findLineups && (
          <LineupSection
            state={state}
            find={findLineups}
            actions={lineupActions}
            role={role}
            t={t}
            onResult={clearError}
            onError={showError}
            onVideos={() => setSection("videos")}
          />
        )}
        {current === "equipment" && loadEquipment && (
          checkingMatch
            ? <Text>{t("tactics.confirmMatch")}</Text>
            : <EquipmentCard action={loadEquipment} result={state?.equipment} t={t} onResult={clearError} onError={showError} />
        )}
        {current === "matchup" && (
          <MatchupSection result={state?.matchup} action={loadMatchup} checkingMatch={checkingMatch} t={t} onResult={clearError} onError={showError} />
        )}
        {current === "videos" && findVideos && (
          <VideoSection
            result={state?.videos}
            action={findVideos}
            suggestion={target?.lineup.name ?? t("tactics.videosDefault")}
            t={t}
            onResult={clearError}
            onError={showError}
          />
        )}
        {current === "library" && (
          <>
            {searchCatalogue && (
              <SearchCard action={searchCatalogue} result={state?.search} role={role} t={t} onResult={clearError} onError={showError} />
            )}
            <CatalogueCard
              action={refreshCatalogue}
              status={state?.catalogue}
              refresh={state?.catalogue_refresh}
              t={t}
              onResult={clearError}
              onError={showError}
            />
          </>
        )}
      </Stack>
    </Page>
  )
}
