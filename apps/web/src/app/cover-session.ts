const storageKey = "sunsort_cover_entered";

// A denied sessionStorage must not prevent entry or reopen the intro on every navigation.
export function createCoverSession(storage: () => Pick<Storage, "getItem" | "setItem">) {
  let inMemory = false;
  return {
    shouldShow(home: boolean, skip: boolean) {
      if (!home) return false;
      if (skip) this.enter();
      if (inMemory) return false;
      try { return storage().getItem(storageKey) !== "1"; }
      catch { return true; }
    },
    enter() {
      if (inMemory) return;
      inMemory = true;
      try { storage().setItem(storageKey, "1"); }
      catch { /* This tab can still use the in-memory flag. */ }
    },
  };
}

export const coverSession = createCoverSession(() => window.sessionStorage);
