"use client";
import { useRef, useState } from "react";
import Link from "next/link";
import type { components } from "@verimed/api-client";

type Encounter = components["schemas"]["WorkspaceModel"];
function clock(milliseconds: number) {
  const seconds = Math.max(0, Math.floor(milliseconds / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}
export function EvidenceWorkspace({ encounter }: { encounter: Encounter }) {
  const audio = useRef<HTMLAudioElement>(null);
  const requestedSeek = useRef<number | null>(null);
  const [position, setPosition] = useState(0);
  const [audioError, setAudioError] = useState(false);
  const [tab, setTab] = useState<"transcript" | "sources" | "chart">(
    "transcript",
  );
  const active = encounter.turns.find(
    (turn) => position >= turn.start_ms && position < turn.end_ms,
  )?.source_id;
  function seek(ms: number) {
    if (!audio.current) return;
    requestedSeek.current = ms / 1000;
    audio.current.currentTime = ms / 1000;
    setPosition(ms);
    void audio.current.play().catch(() => setAudioError(true));
  }
  const noteCharacters = Array.from(encounter.note_text);
  return (
    <div className="evidence-workspace">
      <div className="workspace-crumb">
        <Link href="/worklist">← Worklist</Link>
        <span>Encounter evidence</span>
      </div>
      <div className="encounter-banner">
        <div>
          <p className="caption">PATIENT RECORD</p>
          <h1>{encounter.patient_token}</h1>
          <p className="muted">
            HealthScribe draft · Version 1 ·{" "}
            {new Date(encounter.started_at).toLocaleString("en-IN", {
              timeZone: "Asia/Kolkata",
            })}{" "}
            IST
          </p>
        </div>
        <span className="status">Not audited</span>
      </div>
      <div className="review-notice" role="note">
        <strong>Source evidence, ready for review.</strong>
        <span>
          This is a generated draft. Clinical audit and sign-off are not
          available in this slice. Source links are not verification results.
        </span>
      </div>
      <div className="evidence-grid">
        <section className="panel note-panel" aria-labelledby="note-title">
          <div className="evidence-panel-heading">
            <h2 id="note-title">Clinical note</h2>
            <span className="caption">Read-only draft</span>
          </div>
          <pre className="clinical-note">{encounter.note_text}</pre>
          <details className="note-integrity">
            <summary>Document integrity</summary>
            <p className="caption">SHA-256 · {encounter.note_sha256}</p>
            <p className="caption">
              Character offsets use Unicode code points.
            </p>
          </details>
        </section>
        <section className="panel source-panel" aria-label="Source evidence">
          <div
            className="evidence-tabs"
            role="tablist"
            aria-label="Evidence views"
          >
            {(
              [
                ["transcript", "Transcript"],
                ["sources", "Note sources"],
                ["chart", "Chart context"],
              ] as const
            ).map(([value, label]) => (
              <button
                type="button"
                role="tab"
                id={`tab-${value}`}
                aria-selected={tab === value}
                aria-controls={`panel-${value}`}
                key={value}
                onClick={() => setTab(value)}
              >
                {label}
              </button>
            ))}
          </div>
          <div
            role="tabpanel"
            id={`panel-${tab}`}
            aria-labelledby={`tab-${tab}`}
            tabIndex={0}
            className="evidence-tab-body"
          >
            {tab === "transcript" ? (
              <div id="encounter-transcript">
                {encounter.turns.map((turn) => (
                  <article
                    key={turn.source_id}
                    className={`transcript-turn ${active === turn.source_id ? "playing" : ""}`}
                  >
                    <div>
                      <strong>{turn.speaker_role.toLowerCase()}</strong>
                      <button
                        type="button"
                        className="timestamp"
                        onClick={() => seek(turn.start_ms)}
                        aria-label={`Play ${turn.speaker_role.toLowerCase()} at ${clock(turn.start_ms)}`}
                      >
                        ▶ {clock(turn.start_ms)}
                      </button>
                    </div>
                    <p>{turn.text}</p>
                    <details>
                      <summary>Word timing and confidence</summary>
                      <div className="transcript-words">
                        {encounter.words
                          .filter(
                            (word) => word.source_turn_id === turn.source_id,
                          )
                          .map((word, index) => (
                            <button
                              type="button"
                              key={index}
                              className={
                                position >= word.start_ms &&
                                position < word.end_ms
                                  ? "word-playing"
                                  : ""
                              }
                              onClick={() => seek(word.start_ms)}
                              title={`${clock(word.start_ms)} · Confidence ${word.confidence === null ? "not provided" : word.confidence.toFixed(2)}`}
                            >
                              {word.text}
                            </button>
                          ))}
                      </div>
                    </details>
                  </article>
                ))}
              </div>
            ) : tab === "sources" ? (
              <div className="source-links">
                <p className="caption">
                  HealthScribe links to source segments. These links do not
                  independently verify a claim.
                </p>
                {encounter.evidence.map((link, index) => {
                  const turn = encounter.turns.find((value) =>
                    link.source_segment_ids.includes(value.source_id),
                  );
                  return (
                    <article key={index}>
                      <p>
                        {noteCharacters
                          .slice(link.char_start, link.char_end)
                          .join("")}
                      </p>
                      <button
                        type="button"
                        className="secondary"
                        disabled={!link.references_resolved || !turn}
                        onClick={() => turn && seek(turn.start_ms)}
                      >
                        {link.references_resolved && turn
                          ? `Play source · ${clock(turn.start_ms)}`
                          : "Source reference unresolved"}
                      </button>
                    </article>
                  );
                })}
              </div>
            ) : (
              <div className="chart-snapshot">
                <h3>Allergy context</h3>
                <p className="caption">
                  Coded chart evidence retrieved during generation. This is not
                  a live medication-safety assessment.
                </p>
                {encounter.allergies.length ? (
                  encounter.allergies.map((allergy, index) => (
                    <article key={index}>
                      <strong>{allergy.display}</strong>
                      <p className="caption">
                        {allergy.system} · {allergy.code}
                      </p>
                    </article>
                  ))
                ) : (
                  <p>
                    No coded allergy entries were returned in this
                    generation-time snapshot. This does not confirm the absence
                    of allergies.
                  </p>
                )}
              </div>
            )}
          </div>
        </section>
      </div>
      <section
        className="audio-dock panel"
        aria-label="Encounter audio playback"
      >
        <div className="audio-heading">
          <strong>Source audio</strong>
          <span className="caption">
            {clock(position)} / {clock(encounter.duration_ms)}
          </span>
        </div>
        <svg
          className="transcript-timeline"
          viewBox="0 0 1000 32"
          role="img"
          aria-label="Transcript segment timeline, showing source turn positions"
        >
          {encounter.turns.map((turn) => (
            <rect
              key={turn.source_id}
              x={(turn.start_ms / encounter.duration_ms) * 1000}
              y="8"
              width={Math.max(
                1,
                ((turn.end_ms - turn.start_ms) / encounter.duration_ms) * 1000,
              )}
              height="16"
              rx="3"
              className={active === turn.source_id ? "timeline-active" : ""}
            />
          ))}
          <line
            x1={(position / encounter.duration_ms) * 1000}
            x2={(position / encounter.duration_ms) * 1000}
            y1="0"
            y2="32"
          />
        </svg>
        <div className="audio-controls">
          <audio
            ref={audio}
            src={`/api/encounters/${encounter.id}/audio`}
            controls
            preload="metadata"
            aria-label="Source encounter audio"
            aria-describedby="audio-help"
            onTimeUpdate={() =>
              setPosition((audio.current?.currentTime ?? 0) * 1000)
            }
            onLoadedMetadata={() => {
              if (audio.current && requestedSeek.current !== null) {
                audio.current.currentTime = requestedSeek.current;
                requestedSeek.current = null;
              }
            }}
            onError={() => setAudioError(true)}
          />
          <label htmlFor="playback-speed">Speed</label>
          <select
            id="playback-speed"
            defaultValue="1"
            onChange={(event) => {
              if (audio.current)
                audio.current.playbackRate = Number(event.target.value);
            }}
          >
            {[0.75, 1, 1.25, 1.5].map((speed) => (
              <option value={speed} key={speed}>
                {speed}×
              </option>
            ))}
          </select>
        </div>
        <p className="caption" id="audio-help">
          Select a transcript timestamp or word to play its source audio. The
          timeline shows transcript segments.
        </p>
        {audioError && (
          <p role="alert">
            Playback could not start. Use the audio controls to retry, or reload
            this page to check your session.
          </p>
        )}
      </section>
    </div>
  );
}
