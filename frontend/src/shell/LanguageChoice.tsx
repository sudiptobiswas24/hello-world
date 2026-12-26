import { useQueryClient } from "@tanstack/react-query";

import { useAct } from "../api/hooks";
import { useAccess } from "../auth/me";
import { LANGUAGES, t } from "../lib/i18n";

/**
 * The language the application speaks to this person, kept on the server for them alone (PATCH /api/core/me/), so
 * it follows them to any browser. Chosen, the application is drawn again in it.
 */
export function LanguageChoice() {
  const { me } = useAccess();
  const act = useAct<{ language: string }>();
  const queryClient = useQueryClient();
  const choose = async (language: string) => {
    const outcome = await act.run("PATCH", "/api/core/me/", { language });
    if (outcome.ok) await queryClient.invalidateQueries({ queryKey: ["me"] });
  };
  return (
    <label className="language">
      <span>{t("Language")}</span>
      <select aria-label={t("Language")} value={me.language ?? "en"} disabled={act.pending}
        onChange={(event) => void choose(event.target.value)}>
        {LANGUAGES.map(([code, name]) => <option key={code} value={code}>{name}</option>)}
      </select>
    </label>
  );
}
