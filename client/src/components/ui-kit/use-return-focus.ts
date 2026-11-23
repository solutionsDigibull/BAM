"use client";

import { useEffect } from "react";

/**
 * Put the focus back on whatever opened a drawer when it closes, like antd's Modal does (#972 mui_9_t25).
 * For drawers that are mounted while open: the element focused at mount is the trigger.
 */
export function useReturnFocus() {
  useEffect(() => {
    const trigger = document.activeElement;
    return () => {
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus();
    };
  }, []);
}
