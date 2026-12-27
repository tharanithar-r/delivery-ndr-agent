# Submission blurb

An NDR-rescue agent for Dellivery: it messages customers whose cash-on-delivery parcel failed, fixes
what can be fixed in chat (a new slot, a corrected address, paying online) in their own language, and
writes the outcome into the TMS.

The model reads the message; code decides every outcome — dates and pincodes, STOP, confirmations and
the no-promise rule are deterministic, and customer names, phones and addresses never reach a model.

300-conversation replay: 300/300 outcomes correct, ₹0.0573 per rescued shipment against a ₹10 target.
