import { useEffect, useRef, useState } from "react";
import { Bot, Send } from "lucide-react";

const API = import.meta.env.VITE_API_URL ?? "http://localhost:8000";
const LOOKBACK_MINUTES = 15;

const suggestions = [
  "Why are bookings failing right now?",
  "Find the root cause of the payment timeouts",
  "Which service is failing, and why?",
  "Are passengers being charged without getting a ticket?",
];

const asList = (v) => (Array.isArray(v) ? v : v ? [String(v)] : []);

function Answer({ answer, evidence }) {
  const confidence = String(answer?.confidence ?? "low").toLowerCase();
  const facts = asList(answer?.evidence);
  const actions = asList(answer?.recommended_actions);

  return (
    <div className="rca-block">
      <p className="rca-cause">{answer?.root_cause ?? "No root cause returned."}</p>
      <p className="rca-meta">Confidence: {confidence}</p>

      {facts.length > 0 && (
        <>
          <h4>What the data shows</h4>
          <ul>{facts.map((f, i) => <li key={i}>{f}</li>)}</ul>
        </>
      )}

      {actions.length > 0 && (
        <>
          <h4>Recommended fixes</h4>
          <ul>{actions.map((a, i) => <li key={i}>{a}</li>)}</ul>
        </>
      )}

      {evidence && (
        <details>
          <summary>Evidence from metrics, logs and traces</summary>
          <pre>{JSON.stringify(evidence, null, 2)}</pre>
        </details>
      )}
    </div>
  );
}

export default function PulseAssistant() {
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const scrollRef = useRef(null);

  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [messages, busy]);

  const send = async (text) => {
    const q = text.trim();
    if (!q || busy) return;
    setMessages((m) => [...m, { role: "user", text: q }]);
    setInput("");
    setBusy(true);
    try {
      const res = await fetch(`${API}/api/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: q, minutes: LOOKBACK_MINUTES }),
      });
      if (!res.ok) throw new Error(`backend returned ${res.status}`);
      const data = await res.json();
      setMessages((m) => [...m, { role: "ai", answer: data.answer, evidence: data.evidence }]);
    } catch (err) {
      setMessages((m) => [
        ...m,
        { role: "ai", error: `Could not get an investigation (${err.message}). Check that the backend is running at ${API}.` },
      ]);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section>
      <div className="section-head">
        <h2 className="section-title small">Rail Rakshak CoPilot</h2>
        <span className="incident-pill">1 active incident</span>
      </div>

      <div className="card assistant">
        <div className="assistant-header">
          <div className="avatar"><Bot size={14} /></div>
          <div>
            <div className="assistant-name">Rail Rakshak AI</div>
            <div className="assistant-online">Your SRE copilot is online</div>
          </div>
        </div>

        <div className="chat-scroll" ref={scrollRef}>
          <div className="incident">
            <span className="incident-tag">INCIDENT DETECTED</span>
            <h3>Payment service latency is high</h3>
            <p>Increased gateway timeouts are stopping passengers from completing their bookings.</p>
            <small>Evidence from metrics, logs and traces</small>
          </div>

          <p className="prompt">How can I help you investigate?</p>

          <div className="chips">
            {suggestions.map((s) => (
              <button key={s} className="chip" onClick={() => send(s)}>
                {s}
              </button>
            ))}
          </div>

          {messages.map((m, i) =>
            m.role === "user" ? (
              <div key={i} className="msg user">{m.text}</div>
            ) : (
              <div key={i} className="msg ai">
                {m.error ? m.error : <Answer answer={m.answer} evidence={m.evidence} />}
              </div>
            )
          )}
          {busy && <div className="msg ai typing">Rail Rakshak AI is analyzing…</div>}
        </div>

        <form
          className="input-row"
          onSubmit={(e) => {
            e.preventDefault();
            send(input);
          }}
        >
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Ask Rail Rakshak AI..."
          />
          <button type="submit" aria-label="Send"><Send size={16} /></button>
        </form>
      </div>
    </section>
  );
}