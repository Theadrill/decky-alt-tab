import { definePlugin, callable } from "@decky/api";
import { DropdownItem, PanelSection, PanelSectionRow, SliderField, ToggleField } from "@decky/ui";
import { useEffect, useRef, useState } from "react";
import { FaExchangeAlt } from "react-icons/fa";

interface Status {
  enabled: boolean;
  running: boolean;
  pid: number;
  layout: string;
  thumb_ttl: number;
  error: string;
}

const getStatus = callable<[], Status>("get_status");
const setEnabled = callable<[enabled: boolean], Status>("set_enabled");
const setSettings = callable<[layout: string, thumb_ttl: number], Status>("set_settings");

// All switching logic lives in the backend-managed daemon (alttab_daemon.py):
// it listens to the physical keyboard via evdev and paints its own window
// through gamescope's focusable-apps mechanism. This frontend only exposes
// the toggle, layout mode and thumbnail timer.
function Content() {
  const [status, setStatus] = useState<Status | null>(null);
  const [ttlLocal, setTtlLocal] = useState<number | null>(null);
  const ttlTimer = useRef<number | null>(null);

  useEffect(() => {
    let alive = true;
    const poll = async () => {
      try {
        const s = await getStatus();
        if (alive) setStatus(s);
      } catch {}
    };
    poll();
    const id = window.setInterval(poll, 2000);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
  }, []);

  const onToggle = async (v: boolean) => {
    try {
      setStatus(await setEnabled(v));
    } catch {}
  };

  const applySettings = async (layout: string, ttl: number) => {
    try {
      setStatus(await setSettings(layout, ttl));
    } catch {}
  };

  const onTtlChange = (v: number) => {
    setTtlLocal(v);
    if (ttlTimer.current) window.clearTimeout(ttlTimer.current);
    ttlTimer.current = window.setTimeout(() => {
      setTtlLocal(null);
      void applySettings(status?.layout ?? "thumbs", v);
    }, 600);
  };

  const layout = status?.layout ?? "thumbs";
  const ttlValue = ttlLocal ?? status?.thumb_ttl ?? 300;

  return (
    <PanelSection title="Alt+Tab Switcher">
      <PanelSectionRow>
        <ToggleField
          label="Enable Alt+Tab switcher"
          description="Windows-style Alt+Tab with live thumbnails in Game Mode: hold Alt, Tab to cycle, release to switch. Super opens the switcher too (Enter confirms, Esc cancels). Physical keyboard required."
          checked={!!status?.enabled}
          onChange={onToggle}
        />
      </PanelSectionRow>
      <PanelSectionRow>
        <DropdownItem
          label="Layout"
          rgOptions={[
            { data: "thumbs", label: "Thumbnails" },
            { data: "list", label: "List" },
          ]}
          selectedOption={layout}
          disabled={!status?.enabled}
          onChange={(o) => void applySettings(o.data as string, status?.thumb_ttl ?? 300)}
        />
      </PanelSectionRow>
      <PanelSectionRow>
        <SliderField
          label="Photo timer per app"
          description="Seconds before re-taking an app's thumbnail (Thumbnails mode only). 0 = retake every time."
          value={ttlValue}
          min={0}
          max={900}
          step={30}
          showValue={true}
          disabled={!status?.enabled || layout !== "thumbs"}
          onChange={onTtlChange}
        />
      </PanelSectionRow>
      <PanelSectionRow>
        <div style={{ opacity: 0.7, fontSize: "0.85em" }}>
          {!status
            ? "Loading backend status…"
            : !status.enabled
              ? "Disabled" + (status.error ? ` (last error: ${status.error})` : "")
              : status.running
                ? `Running (PID ${status.pid})`
                : "Enabled but daemon not running" + (status.error ? ` — ${status.error}` : "")}
        </div>
      </PanelSectionRow>
    </PanelSection>
  );
}

export default definePlugin(() => {
  return {
    // The name shown in various decky menus
    name: "Alt+Tab Switcher",
    // The element displayed at the top of your plugin's menu
    titleView: <>Alt+Tab Switcher</>,
    // The content of your plugin's menu
    content: <Content />,
    // The icon displayed in the plugin list
    icon: <FaExchangeAlt />,
    // The function triggered when your plugin unloads.
    // Backend owns the daemon lifecycle; nothing to clean up here.
    onDismount() {},
  };
});
