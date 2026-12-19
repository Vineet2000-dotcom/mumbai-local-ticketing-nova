import { useEffect, useState } from "react";
import { Activity } from "lucide-react";
import StatCard from "./components/StatCard.jsx";
import ServiceTopology from "./components/ServiceTopology.jsx";
import PulseAssistant from "./components/PulseAssistant.jsx";

const API = import.meta.env.VITE_API_URL ?? "http://localhost:8000";
const REFRESH_MS = 10000;

export default function App() {
  const [stats, setStats] = useState([]);
  const [services, setServices] = useState([]);
  const [error, setError] = useState("");

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const res = await fetch(`${API}/api/overview`);
        if (!res.ok) throw new Error(`backend returned ${res.status}`);
        const data = await res.json();
        if (!alive) return;
        setStats(data.stats ?? []);
        setServices(data.services ?? []);
        setError("");
      } catch (e) {
        if (alive) setError(`Live data unavailable (${e.message}). Is the backend running at ${API}?`);
      }
    };
    load();
    const t = setInterval(load, REFRESH_MS);
    return () => { alive = false; clearInterval(t); };
  }, []);

  return (
    <div className="page">
      <header className="topbar">
        <Activity size={20} />
        <h1>Rail Rakshak AI</h1>
        <span className="subtitle">Mumbai Local ticketing and payments - live observability copilot</span>
      </header>

      {error && <div className="banner">{error}</div>}

      <section className="stats">
        {stats.map((s) => <StatCard key={s.label} label={s.label} value={s.value} />)}
      </section>

      <div className="grid">
        <ServiceTopology services={services} />
        <PulseAssistant />
      </div>
    </div>
  );
}
