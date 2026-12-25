import { dateTime } from "../lib/format";
import { ListView, type Column, type Facet } from "./ListView";

interface SignIn { id: number; user_name: string; username: string; kind: string; kind_label: string; detail: string; address: string | null; device: string; at: string }

const FACETS: Facet[] = [
  { label: "Failed", params: { kind: "failed" } },
  { label: "Signed in", params: { kind: "signed_in" } },
  { label: "Signed out", params: { kind: "signed_out" } },
  { label: "Ended by its limits", params: { kind: "ended" } },
];

const when: Column<SignIn> = { key: "at", label: "When", sort: "at", width: "11rem", render: (row) => dateTime(row.at) };
const what: Column<SignIn> = { key: "kind_label", label: "What", width: "13rem" };
const rest: Column<SignIn>[] = [
  { key: "detail", label: "How" },
  { key: "address", label: "Address", width: "9rem" },
  { key: "device", label: "Device" },
];

/** A person's own sign-ins, failures under their name and sign-outs (apps/core/sign_ins.py). */
export function MySignIns() {
  return (
    <ListView<SignIn> title="My sign-ins" endpoint="/api/core/sign-ins/" columns={[when, what, ...rest]} facets={FACETS}
      noun={["sign-in", "sign-ins"]} searchHint="Address, device" emptyHint="Each sign-in, failed one and sign-out under your name is kept here." />
  );
}

/** Everyone's, for whoever keeps logins, the auditor and the administrator. */
export default function SignIns() {
  return (
    <ListView<SignIn> title="Sign-ins" endpoint="/api/core/sign-in-log/" facets={FACETS} noun={["sign-in", "sign-ins"]}
      columns={[when, { key: "username", label: "Name signed in with", width: "11rem" }, { key: "user_name", label: "Login" }, what, ...rest]}
      searchHint="Name, address, device" />
  );
}
