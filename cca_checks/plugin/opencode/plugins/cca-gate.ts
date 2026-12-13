// CCA-Audit's gate for opencode. It decides nothing itself: every shell, subagent and edit call,
// and the end of every root session's turn, goes to cca_opencode_gate.py, which runs the
// guards Claude Code runs as hooks. `cca-audit install-opencode` writes this file and the
// Python it names.
import { Plugin } from "@opencode/plugin"
import { spawn } from "node:child_process"
import { fileURLToPath } from "node:url"

const PYTHON = "__CCA_PYTHON__"
const GATE = fileURLToPath(new URL("../cca-audit/hooks/cca_opencode_gate.py", import.meta.url))

type Result = { status: number | null; stdout: string; stderr: string }

function gate(event: object): Promise<Result> {
  return new Promise((resolve, reject) => {
    const child = spawn(PYTHON, [GATE], { stdio: ["pipe", "pipe", "pipe"] })
    let stdout = ""
    let stderr = ""
    child.stdout.setEncoding("utf8").on("data", (chunk: string) => (stdout += chunk))
    child.stderr.setEncoding("utf8").on("data", (chunk: string) => (stderr += chunk))
    child.on("error", reject)
    child.on("close", (status) => resolve({ status, stdout, stderr }))
    child.stdin.end(JSON.stringify(event))
  })
}

export default Plugin.define({
  id: "cca-gate",
  async setup(ctx) {
    const cwd = ctx.location.directory

    const gated = new Set(["shell", "subagent", "edit", "write", "patch"])
    await ctx.tool.hook("execute.before", async (event: any) => {
      if (!gated.has(event.tool)) return
      const result = await gate({
        event: "tool", tool: event.tool, agent: event.agent, input: event.input, cwd,
      })
      if (result.status === 2) throw new Error(result.stderr.trim() || "CCA pipeline gate: blocked")
    })

    // Claude Code's Stop hook: when a root session ends its turn with a CCA run open, the
    // guard's reason goes back to it as a prompt. A subagent's child session is never held.
    const continued = new Set<string>()
    const controller = new AbortController()
    void (async () => {
      for await (const event of ctx.event.subscribe({ signal: controller.signal }) as AsyncIterable<any>) {
        if (event.type !== "session.execution.succeeded") continue
        const sessionID = event.data?.sessionID
        if (!sessionID) continue
        try {
          const info: any = await ctx.session.get({ sessionID })
          if (info?.parentID) continue
          const result = await gate({
            event: "stop", session_id: sessionID, cwd, stop_hook_active: continued.has(sessionID),
          })
          const reason = result.stdout.trim()
          if (!reason) {
            continued.delete(sessionID)
            continue
          }
          continued.add(sessionID)
          await ctx.session.prompt({ sessionID, text: reason })
        } catch (error) {
          // The stop guard fails open by design; one failed check must not end the loop
          // that checks every later turn.
          console.error("cca-gate: stop check failed", error)
        }
      }
    })()
    return () => controller.abort()
  },
})
