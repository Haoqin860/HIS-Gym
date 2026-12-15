"""UI affordances only. Business conditions always stay in the task instructions."""


def manual(track, name):
    if track == "practice":
        return (
            "Queue rows open a record. A highlighted row is selected. Tabs display one register at a time. "
            "Read entries in publication order. For editable fields, click inside, press Ctrl+a to "
            "replace, type, then click Save changes and inspect the status. Finish separately for each role."
        )
    if name.startswith("contact_pair:"):
        if name.startswith("contact_pair:openhospital-"):
            return ("OpenHospital uses a desktop form. Click a field to focus it. Ctrl+a selects its "
                    "contents. Cancel discards pending edits. OK can commit them.")
        if name.startswith("contact_pair:marley-"):
            return ("Marley Desk uses a document form. Click a field to focus it. Ctrl+a selects its "
                    "contents. Save can commit pending edits. Allow the form to settle.")
    if name.startswith("openhospital"):
        return (
            "OpenHospital uses a desktop main menu. Open the relevant module there. Select a row before "
            "using a detail button. A modal must be closed before returning to the list. Cancel discards "
            "unsubmitted edits. OK can commit them."
        )
    if name.startswith("marley"):
        return (
            "Desk uses the current document's toolbar for actions. A dialog may offer Edit Full Form. "
            "Wait for a form to settle before typing. Tab can insert characters in a rich-text editor. "
            "Use the visible Save action to commit authorized edits."
        )
    if name.startswith("gnuhealth"):
        return (
            "Sao has global menu search and a separate list filter. Select the desired row before "
            "pressing a row action. Role changes open separate sessions and require a fresh lookup."
        )
    raise ValueError("No UI guide defined for selector")
