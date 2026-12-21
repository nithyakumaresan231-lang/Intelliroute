import { useState } from "react";
import { Link } from "react-router-dom";
import {
  Bot,
  Loader2,
  Send,
  SlidersHorizontal,
  Trash2,
  User,
} from "lucide-react";
import { useAsyncData } from "../hooks/useAsyncData";
import {
  createChatCompletion,
  extractApiError,
  fetchModels,
} from "../services/api";
import type {
  ApiErrorInfo,
  ChatCompletionResponse,
  ChatMessageInput,
} from "../types/api";
import { ErrorBanner } from "../components/StatePanels";
import { RoutingTraceView } from "../components/RoutingTraceView";

interface TurnRecord {
  userPrompt: string;
  response: ChatCompletionResponse;
}

export function PlaygroundPage() {
  const {
    data: modelData,
    loading: modelsLoading,
    error: modelsError,
    refresh: refreshModels,
  } = useAsyncData(() => fetchModels({ includeDisabled: false }), []);

  const [selectedModel, setSelectedModel] = useState<string>("auto");
  const [routingPolicy, setRoutingPolicy] = useState<string>("adaptive");
  const [taskHint, setTaskHint] = useState<string>("");
  const [systemPrompt, setSystemPrompt] = useState<string>("");
  const [promptInput, setPromptInput] = useState<string>("");
  const [temperature, setTemperature] = useState<number>(0.2);
  const [maxTokens, setMaxTokens] = useState<number>(256);

  const [conversation, setConversation] = useState<ChatMessageInput[]>([]);
  const [history, setHistory] = useState<TurnRecord[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<ApiErrorInfo | null>(null);

  const enabledModels = modelData?.models ?? [];
  const latestTurn = history[history.length - 1] ?? null;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const trimmed = promptInput.trim();
    if (!trimmed || submitting) return;

    setSubmitting(true);
    setSubmitError(null);

    const nextMessages: ChatMessageInput[] = [];
    if (systemPrompt.trim()) {
      nextMessages.push({ role: "system", content: systemPrompt.trim() });
    }
    nextMessages.push(...conversation, { role: "user", content: trimmed });

    const metadata: Record<string, unknown> = {
      source: "playground-ui",
    };
    if (selectedModel === "auto") {
      metadata.routing_policy = routingPolicy;
      if (taskHint) {
        metadata.task_type = taskHint;
      }
    }

    try {
      const response = await createChatCompletion({
        model: selectedModel,
        messages: nextMessages,
        temperature,
        max_tokens: maxTokens,
        stream: false,
        metadata,
      });

      const assistantText = response.choices[0]?.message?.content ?? "";
      setConversation((prev) => [
        ...prev,
        { role: "user", content: trimmed },
        { role: "assistant", content: assistantText },
      ]);
      setHistory((prev) => [...prev, { userPrompt: trimmed, response }]);
      setPromptInput("");
    } catch (err) {
      setSubmitError(extractApiError(err));
    } finally {
      setSubmitting(false);
    }
  }

  function handleClear() {
    setConversation([]);
    setHistory([]);
    setSubmitError(null);
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-slate-400">
          Send live non-streaming requests through{" "}
          <code className="rounded bg-[#161a26] px-1.5 py-0.5 text-xs text-indigo-300">
            POST /api/v1/chat/completions
          </code>{" "}
          using automatic routing or an explicit registered model.
        </p>
        <span className="rounded-md border border-[#252c3f] bg-[#11141d] px-2.5 py-1 font-mono text-[11px] text-slate-400">
          Mode: Non-streaming
        </span>
      </div>

      {modelsError && (
        <ErrorBanner error={modelsError} onRetry={() => void refreshModels()} />
      )}

      <div className="grid gap-6 lg:grid-cols-3">
        {/* Controls panel */}
        <div className="space-y-4 rounded-xl border border-[#1f2433] bg-[#11141d] p-4 lg:col-span-1">
          <div className="flex items-center gap-2 text-sm font-semibold text-slate-100">
            <SlidersHorizontal className="h-4 w-4 text-indigo-400" />
            <span>Request Parameters</span>
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="playground-model"
              className="block text-xs font-medium text-slate-300"
            >
              Model Selection
            </label>
            <select
              id="playground-model"
              value={selectedModel}
              onChange={(e) => setSelectedModel(e.target.value)}
              disabled={modelsLoading || submitting}
              className="w-full rounded-lg border border-[#252c3f] bg-[#0b0d13] px-3 py-2 text-sm text-slate-100 focus:border-indigo-500 focus:outline-none"
            >
              <option value="auto">auto — Resource-Aware Adaptive Routing</option>
              {enabledModels.map((m) => (
                <option key={m.id} value={m.name}>
                  {m.name} ({m.provider} · {m.health.state})
                </option>
              ))}
            </select>
            {!modelsLoading && enabledModels.length === 0 && (
              <p className="text-xs text-amber-300">
                No enabled models returned by registry. Check Model Registry / Ollama.
              </p>
            )}
          </div>

          {selectedModel === "auto" && (
            <div className="grid gap-3 rounded-lg border border-indigo-500/20 bg-indigo-500/5 p-3">
              <div>
                <label
                  htmlFor="routing-policy"
                  className="block text-xs font-medium text-slate-300"
                >
                  Routing Policy
                </label>
                <select
                  id="routing-policy"
                  value={routingPolicy}
                  onChange={(e) => setRoutingPolicy(e.target.value)}
                  disabled={submitting}
                  className="mt-1 w-full rounded-lg border border-[#252c3f] bg-[#0b0d13] px-2.5 py-1.5 text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
                >
                  <option value="adaptive">adaptive (resource + history + priority)</option>
                  <option value="fixed_priority">fixed_priority</option>
                  <option value="round_robin">round_robin</option>
                </select>
              </div>
              <div>
                <label
                  htmlFor="task-hint"
                  className="block text-xs font-medium text-slate-300"
                >
                  Task Classification Hint (Optional)
                </label>
                <select
                  id="task-hint"
                  value={taskHint}
                  onChange={(e) => setTaskHint(e.target.value)}
                  disabled={submitting}
                  className="mt-1 w-full rounded-lg border border-[#252c3f] bg-[#0b0d13] px-2.5 py-1.5 text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
                >
                  <option value="">Auto-classify via rule heuristics</option>
                  <option value="general">general</option>
                  <option value="coding">coding</option>
                  <option value="reasoning">reasoning</option>
                  <option value="summarization">summarization</option>
                </select>
              </div>
            </div>
          )}

          <div className="space-y-1.5">
            <label
              htmlFor="system-prompt"
              className="block text-xs font-medium text-slate-300"
            >
              System Message (Optional)
            </label>
            <textarea
              id="system-prompt"
              rows={2}
              value={systemPrompt}
              onChange={(e) => setSystemPrompt(e.target.value)}
              disabled={submitting}
              placeholder="e.g. You are a concise technical assistant."
              className="w-full rounded-lg border border-[#252c3f] bg-[#0b0d13] px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:border-indigo-500 focus:outline-none"
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label
                htmlFor="temperature-input"
                className="block text-xs font-medium text-slate-300"
              >
                Temperature ({temperature})
              </label>
              <input
                id="temperature-input"
                type="range"
                min="0"
                max="2"
                step="0.1"
                value={temperature}
                onChange={(e) => setTemperature(Number(e.target.value))}
                disabled={submitting}
                className="mt-2 w-full accent-indigo-500"
              />
            </div>
            <div>
              <label
                htmlFor="max-tokens-input"
                className="block text-xs font-medium text-slate-300"
              >
                Max Tokens
              </label>
              <input
                id="max-tokens-input"
                type="number"
                min={1}
                max={4096}
                value={maxTokens}
                onChange={(e) =>
                  setMaxTokens(Math.max(1, Math.min(4096, Number(e.target.value) || 1)))
                }
                disabled={submitting}
                className="mt-1 w-full rounded-lg border border-[#252c3f] bg-[#0b0d13] px-2.5 py-1.5 font-mono text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
              />
            </div>
          </div>

          {conversation.length > 0 && (
            <button
              type="button"
              onClick={handleClear}
              disabled={submitting}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg border border-[#252c3f] bg-[#0b0d13] px-3 py-2 text-xs font-medium text-slate-300 transition hover:border-rose-500/40 hover:text-rose-200"
            >
              <Trash2 className="h-3.5 w-3.5" />
              Clear Conversation ({history.length} turns)
            </button>
          )}
        </div>

        {/* Conversation & composer */}
        <div className="flex flex-col rounded-xl border border-[#1f2433] bg-[#11141d] lg:col-span-2">
          <div className="flex-1 space-y-4 overflow-y-auto p-4 min-h-[320px] max-h-[520px]">
            {history.length === 0 && !submitting && (
              <div className="flex h-full min-h-[260px] flex-col items-center justify-center text-center text-xs text-slate-400">
                <Bot className="h-8 w-8 text-indigo-400/70" />
                <p className="mt-2 font-medium text-slate-200">
                  Ready for live inference
                </p>
                <p className="mt-1 max-w-sm">
                  Enter a prompt below. IntelliRoute will route the request, measure
                  actual latency and token counts, and show the full routing decision.
                </p>
              </div>
            )}

            {history.map((turn) => (
              <div key={turn.response.id} className="space-y-3">
                <div className="flex items-start gap-2.5">
                  <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-[#1c2130] text-slate-300">
                    <User className="h-3.5 w-3.5" />
                  </div>
                  <div className="rounded-xl border border-[#252c3f] bg-[#161a26] px-3.5 py-2.5 text-sm text-slate-100 whitespace-pre-wrap">
                    {turn.userPrompt}
                  </div>
                </div>

                <div className="flex items-start gap-2.5">
                  <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-indigo-500/20 text-indigo-300 ring-1 ring-indigo-500/30">
                    <Bot className="h-3.5 w-3.5" />
                  </div>
                  <div className="flex-1 space-y-2">
                    <div className="rounded-xl border border-[#242a3b] bg-[#0e1118] px-3.5 py-2.5 text-sm text-slate-100 whitespace-pre-wrap">
                      {turn.response.choices[0]?.message?.content ?? ""}
                    </div>
                    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 font-mono text-[11px] text-slate-400">
                      <span>
                        model: <strong className="text-indigo-300">{turn.response.model}</strong>
                      </span>
                      <span>policy: {turn.response.routing.policy_name}</span>
                      <span>latency: {turn.response.latency_ms} ms</span>
                      <span>
                        tokens:{" "}
                        {turn.response.usage
                          ? `${turn.response.usage.prompt_tokens ?? "?"} in / ${turn.response.usage.completion_tokens ?? "?"} out (${turn.response.usage.total_tokens ?? "?"} total)`
                          : "Not reported"}
                      </span>
                      <Link
                        to={`/requests/${turn.response.id}`}
                        className="text-indigo-300 hover:underline"
                      >
                        trace: {turn.response.id.slice(0, 8)}…
                      </Link>
                    </div>
                  </div>
                </div>
              </div>
            ))}

            {submitting && (
              <div className="flex items-center gap-2 rounded-lg border border-indigo-500/30 bg-indigo-500/10 px-3 py-2 text-xs text-indigo-200">
                <Loader2 className="h-4 w-4 animate-spin" />
                <span>Executing request through IntelliRoute gateway…</span>
              </div>
            )}
          </div>

          {submitError && (
            <div className="px-4 pb-3">
              <ErrorBanner error={submitError} />
            </div>
          )}

          <form
            onSubmit={(e) => void handleSubmit(e)}
            className="border-t border-[#1f2433] p-4"
          >
            <div className="flex flex-col gap-2 sm:flex-row">
              <label htmlFor="playground-prompt" className="sr-only">
                Prompt message
              </label>
              <input
                id="playground-prompt"
                type="text"
                value={promptInput}
                onChange={(e) => setPromptInput(e.target.value)}
                disabled={submitting}
                placeholder="Ask IntelliRoute anything (e.g. Write a Python function to reverse a string)..."
                className="flex-1 rounded-lg border border-[#252c3f] bg-[#0b0d13] px-3.5 py-2.5 text-sm text-slate-100 placeholder:text-slate-500 focus:border-indigo-500 focus:outline-none"
              />
              <button
                type="submit"
                disabled={submitting || !promptInput.trim()}
                className="inline-flex items-center justify-center gap-2 rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-medium text-white transition hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {submitting ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Send className="h-4 w-4" />
                )}
                Send
              </button>
            </div>
          </form>
        </div>
      </div>

      {/* Latest Routing Explanation */}
      {latestTurn && (
        <RoutingTraceView
          policyName={latestTurn.response.routing.policy_name}
          policyVersion={latestTurn.response.routing.policy_version}
          selectedModel={latestTurn.response.routing.selected_model}
          provider={latestTurn.response.routing.provider}
          explanation={latestTurn.response.routing.explanation}
          taskCategory={latestTurn.response.routing.task_category}
          candidatesConsidered={latestTurn.response.routing.candidates_considered}
          excludedCandidates={latestTurn.response.routing.excluded_candidates}
          scores={latestTurn.response.routing.scores}
          fallbackUsed={latestTurn.response.routing.fallback_used}
          originalModel={latestTurn.response.routing.original_model}
          fallbackAttempts={latestTurn.response.routing.fallback_attempts}
        />
      )}
    </div>
  );
}
