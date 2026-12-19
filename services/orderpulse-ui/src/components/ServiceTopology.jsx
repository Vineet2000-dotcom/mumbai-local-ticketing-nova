import { Server } from "lucide-react";

export default function ServiceTopology({ services }) {
  return (
    <section>
      <h2 className="section-title">Service topology</h2>
      <div className="card topology">
        {services.map((s) => {
          const ok = s.status === "Healthy";
          return (
            <div key={s.name} className={`service ${ok ? "ok" : "bad"}`}>
              <Server size={16} />
              <span className="service-name">{s.name}</span>
              <span className="service-status">{s.status}</span>
            </div>
          );
        })}
      </div>
    </section>
  );
}
