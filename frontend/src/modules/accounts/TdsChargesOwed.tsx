import { Link } from "react-router";
import { useAccess } from "../../auth/me";
import { ReportView } from "../../views/ReportView";

type Row = Record<string, unknown>;
type Owed = { as_of: string; interest: Row[]; fees: Row[] };

/** Nothing left: the server's exact text of a zero, never read as a number (lib/format). */
const nothing = (value: unknown) => /^-?0(\.0+)?$/.test(String(value ?? "0"));

/** The interest and fee rows as one table: what each is on, worked between which days, and what is left to book. */
function rows(data: Owed): Row[] {
  const interest = data.interest.map((row) => ({
    ...row, what: row.kind_label, on: `${String(row.bill)}, ${String(row.vendor)} (${String(row.section_code)})`,
    span: `${String(row.months)} month(s)`,
    // On a purchase bill's deduction, or on a broker's bill (its 194H): the form is opened on the one the row is on.
    book: row.bookable && !nothing(row.to_book)
      ? `/accounts/tds-charges/new?kind=${String(row.kind)}&${row.broker_bill
        ? `broker_bill=${String(row.broker_bill)}` : `deduction=${String(row.deduction)}`}` : "",
  }));
  const fees = data.fees.map((row) => ({
    ...row, what: "Fee: statement filed late (s.234E)", on: `${String(row.form_label)} from ${String(row.quarter_start)}`,
    worked_from: row.due_on, span: `${String(row.days)} day(s)`,
    book: !nothing(row.to_book)
      ? `/accounts/tds-charges/new?kind=late_filing&form=${String(row.form)}&quarter_start=${String(row.quarter_start)}` : "",
  }));
  return [...interest, ...fees];
}

/**
 * What the law charges on the TDS kept here, to a day: interest on each deduction (a purchase bill's, or a broker's
 * bill's 194H) made or paid over late, and the
 * fee on each quarter's statement filed late, with what is booked of it and what is left. The rule's own reading of
 * "a month or part" is booked; where TRACES counts calendar months and would ask more, it is said beside it.
 */
export default function TdsChargesOwed() {
  // Read by the Controller too, who books nothing: Book is offered only to whoever the server lets book.
  const { can } = useAccess();
  const books = can("purchasing.add_tdscharge");
  return (
    <ReportView<Owed, Row>
      title="TDS interest and fees owed"
      endpoint="/api/gst/tds-charges/owed/"
      params={[{ key: "as_of", label: "To", kind: "date", initial: "today" }]}
      rows={rows}
      columns={[
        { key: "what", label: "Charge" },
        { key: "on", label: "On" },
        { key: "worked_from", label: "From", kind: "date", width: "8rem" },
        { key: "worked_to", label: "To", kind: "date", width: "8rem" },
        { key: "due_on", label: "Due", kind: "date", width: "8rem" },
        { key: "span", label: "For", width: "7rem" },
        { key: "base", label: "On tax", kind: "money", width: "8rem" },
        { key: "worked", label: "Worked", kind: "money", width: "8rem" },
        { key: "booked", label: "Booked", kind: "money", width: "8rem" },
        { key: "to_book", label: "To book", kind: "money", width: "8rem" },
        { key: "traces", label: "TRACES would ask", kind: "money", width: "9rem" },
        { key: "why", label: "" },
        { key: "_book", label: "", width: "6rem", render: (row) => (books && row.book ? <Link to={String(row.book)}>Book</Link> : null) },
      ]}
      empty="Nothing is owed: every deduction was made and paid over in time, and every statement filed by its day."
    />
  );
}
