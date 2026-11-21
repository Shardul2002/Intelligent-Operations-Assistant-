# emails - supplier correspondence (read-only)

- Mail between procurement and suppliers, grouped in threads, mostly about purchase orders: delivery confirmations, delay
  and quality-hold notices, and quotes with terms (minimum order quantity, lead time, price validity, expedite fee).
- Written the way people write: dates such as "Mon 3 Nov", "03/11" or "w/c 24 Nov", abbreviations ("bal", "ETA", "PO4001"),
  suppliers under aliases or short names, earlier mail quoted inside replies (lines starting ">").
- Mail is dated by `sent_at`. A supplier's later message can contradict an earlier one, and an order record can lag what a
  supplier last said.
- Each message lists the dates found in its text, normalised to ISO with the sentence they sit in, whether they sit in quoted
  text, and what was assumed to read them. Vague phrases ("by Friday", "next week") are listed apart because they are not dates.
  These are located by code. Whether a date is a promise, a hope, an offer or history is not decided there.
- Not in this source: attachments, mail with customers, internal chat, order quantities or stock (those are in the ERP).
