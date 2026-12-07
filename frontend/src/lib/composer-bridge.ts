/** Lets side panels (Copilot) put text into a conversation's composer without lifting its state. */
export type ComposerTarget = "reply" | "note";
type Listener = (text: string, target: ComposerTarget, mode: "replace" | "append") => void;

const listeners = new Map<string, Set<Listener>>();

export function onComposerInsert(conversationId: string, fn: Listener): () => void {
  const set = listeners.get(conversationId) ?? new Set<Listener>();
  set.add(fn);
  listeners.set(conversationId, set);
  return () => { set.delete(fn); };
}

export function insertIntoComposer(conversationId: string, text: string, target: ComposerTarget = "reply", mode: "replace" | "append" = "replace") {
  listeners.get(conversationId)?.forEach((fn) => fn(text, target, mode));
}
