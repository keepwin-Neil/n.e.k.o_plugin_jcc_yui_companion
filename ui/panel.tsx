import { ActionButton, Alert, Card, Heading, Inline, Page, RefreshButton, Stack, StatusBadge, Text, useEffect, useState } from "@neko/plugin-ui"
import type { PluginSurfaceProps } from "@neko/plugin-ui"

type PersonaOption = { id: string; label: string; approach?: string; preview: string }

type CompanionState = {
  mode?: "idle" | "quiet" | "watching"
  look_pending?: boolean
  look_feedback?: string
  mouse_passthrough?: boolean
  invite_on_launch?: boolean
  launch_invitation?: string
  persona?: string
  personas?: PersonaOption[]
  role?: string
}

const modeCopy = {
  idle: { label: "就绪", hint: "选择这局的陪伴方式。" },
  quiet: { label: "安静陪聊", hint: "可以在角色聊天里问配装、羁绊和海克斯。" },
  watching: { label: "边看边聊", hint: "游戏在前台时，陪伴角色会间隔一段时间看一眼。" },
}

export default function Panel({ state, actions, api }: PluginSurfaceProps<CompanionState>) {
  const [error, setError] = useState("")
  const control = actions.find((action) => action.id === "companion_control")
  const invitation = actions.find((action) => action.id === "set_launch_invitation")
  const answerInvitation = actions.find((action) => action.id === "answer_launch_invitation")
  const changePersona = actions.find((action) => action.id === "set_companion_persona")
  const personas = state?.personas ?? []
  const currentPersona = personas.find((persona) => persona.id === state?.persona)
  const mode = control ? state?.mode : undefined
  const current = mode ? modeCopy[mode] : undefined
  const inviteToken = mode === "idle" && answerInvitation ? state?.launch_invitation : undefined
  const monitorStatus = mode !== undefined && (
    mode !== "idle" || state?.invite_on_launch === true || state?.look_pending === true
  )
  const showError = (problem: Error) => setError(problem.message || "这次操作没有完成，请刷新状态后再试。")
  const clearError = () => setError("")

  useEffect(() => {
    if (!monitorStatus) return
    let refreshing = false
    const timer = setInterval(async () => {
      if (refreshing) return
      refreshing = true
      try {
        await api.refresh()
      } catch {
        // The next tick can refresh again after a transient host failure.
      } finally {
        refreshing = false
      }
    }, 2000)
    return () => clearInterval(timer)
  }, [api, monitorStatus])

  return (
    <Page title="金铲铲陪伴">
      <Card>
        <Stack gap={12}>
          <Inline gap={12} wrap align="center">
            <StatusBadge tone={current ? "success" : "warning"}>{current?.label ?? "等待插件启动"}</StatusBadge>
            {state?.mouse_passthrough && <StatusBadge tone="success">鼠标已放行</StatusBadge>}
            {state?.role && <Text>陪伴角色 {state.role}</Text>}
          </Inline>
          <Text>
            {inviteToken
              ? "要一起玩金铲铲吗？"
              : state?.look_feedback ?? current?.hint ?? "请先在插件卡片上启动 Yui 金铲铲陪伴。"}
          </Text>
          <Inline gap={8} wrap>
            {answerInvitation && inviteToken && (
              <>
                <ActionButton
                  action={answerInvitation}
                  values={{ token: inviteToken, decision: "watch" }}
                  tone="primary"
                  onResult={clearError}
                  onError={showError}
                >
                  边看边聊
                </ActionButton>
                <ActionButton
                  action={answerInvitation}
                  values={{ token: inviteToken, decision: "accept" }}
                  onResult={clearError}
                  onError={showError}
                >
                  安静陪聊
                </ActionButton>
                <ActionButton
                  action={answerInvitation}
                  values={{ token: inviteToken, decision: "skip" }}
                  onResult={clearError}
                  onError={showError}
                >
                  这次跳过
                </ActionButton>
              </>
            )}
            {control && mode === "idle" && !inviteToken && (
              <>
                <ActionButton action={control} values={{ action: "watch" }} tone="primary" onResult={clearError} onError={showError}>
                  边看边聊
                </ActionButton>
                <ActionButton action={control} values={{ action: "start" }} onResult={clearError} onError={showError}>
                  安静陪聊
                </ActionButton>
              </>
            )}
            {control && (mode === "quiet" || mode === "watching") && (
              <>
                <ActionButton action={control} values={{ action: "look" }} tone="primary" onResult={clearError} onError={showError}>
                  看一眼棋盘
                </ActionButton>
                <ActionButton action={control} values={{ action: mode === "watching" ? "quiet" : "watch" }} onResult={clearError} onError={showError}>
                  {mode === "watching" ? "暂停看图" : "边看边聊"}
                </ActionButton>
                <ActionButton action={control} values={{ action: "stop" }} onResult={clearError} onError={showError}>
                  结束陪伴
                </ActionButton>
              </>
            )}
            <RefreshButton label="刷新状态" onRefresh={clearError} onError={showError} />
          </Inline>
          {invitation && typeof state?.invite_on_launch === "boolean" && (
            <Inline gap={8} wrap align="center">
              <Text>打开金铲铲时邀请我</Text>
              <ActionButton
                action={invitation}
                values={{ enabled: !state.invite_on_launch }}
                onResult={clearError}
                onError={showError}
              >
                {state.invite_on_launch ? "关闭邀请" : "开启邀请"}
              </ActionButton>
            </Inline>
          )}
        </Stack>
      </Card>
      {changePersona && currentPersona && (
        <Card>
          <Stack gap={8}>
            <Heading>陪玩人设</Heading>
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
                  {persona.label}
                </ActionButton>
              ))}
            </Inline>
            {currentPersona.approach && <Text>{currentPersona.approach}</Text>}
            <Text>{currentPersona.label}示例「{currentPersona.preview}」</Text>
          </Stack>
        </Card>
      )}
      {error && <Alert tone="danger" message={error} />}
    </Page>
  )
}
