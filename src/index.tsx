import { definePlugin, routerHook } from "@decky/api";
import { FaExchangeAlt } from "react-icons/fa";
import { SettingsPanel } from "./components/SettingsPanel";
import { SwitcherOverlay } from "./components/SwitcherOverlay";
import { useOverlaySession } from "./hooks/useOverlaySession";
import { forceOverlayCleanup } from "./steam/overlay";

const GLOBAL_COMPONENT_NAME = "AltTabSwitcherOverlay";

function OverlayHost() {
  const ctrl = useOverlaySession();
  return <SwitcherOverlay ctrl={ctrl} />;
}

export default definePlugin(() => {
  routerHook.addGlobalComponent(GLOBAL_COMPONENT_NAME, OverlayHost);

  return {
    name: "Alt+Tab Switcher",
    titleView: <>Alt+Tab Switcher</>,
    content: <SettingsPanel />,
    icon: <FaExchangeAlt />,
    onDismount() {
      routerHook.removeGlobalComponent(GLOBAL_COMPONENT_NAME);
      forceOverlayCleanup();
    },
  };
});
