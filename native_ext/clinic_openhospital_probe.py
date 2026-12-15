"""Read-only Swing observer for OpenHospital OPD calibration.

OpdCells is separate from the pinned login / geometry agent. It runs on the
event thread only on request, cannot inject events, never reads the backing
table model, and will not export clipped cells or password fields. Build the
included source with javac --release 17 -g:none OpdCells.java. The pinned
portable JRE needs no compiler, network or host JAR.
"""

import base64
import hashlib
import zipfile
import zlib
from pathlib import Path

from pilot.runner import EpisodeError

SOURCE = r"""
import java.awt.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.Base64;
import javax.swing.*;
import javax.swing.border.TitledBorder;
import javax.swing.table.JTableHeader;

public final class OpdCells {
    public static void premain(String dir) {
        Path path = Path.of(dir);
        SwingUtilities.invokeLater(() -> new Timer(100, e -> {
            try {
                if (!Files.deleteIfExists(path.resolve("opd.request"))) return;
                StringBuilder out = new StringBuilder();
                for (Window w : Window.getWindows()) {
                    if (!w.isShowing()) continue;
                    String kind = w.getClass().getSimpleName();
                    if (!w.isActive()) continue;
                    if (!kind.equals("AdmittedPatientBrowser") && !kind.equals("PatientInsert")
                         && !w.getClass().getName().startsWith("org.isf.opd.gui.")) continue;
                    if (w.getClass().getName().startsWith("org.isf.opd.gui.")
                        && !kind.equalsIgnoreCase("OpdBrowser")) {
                        send(w,w,new Rectangle(0,0,w.getWidth(),w.getHeight()),"opdpeer",0,0,"","",out);
                    }
                    int[] tables = {0};
                    visit(w, w, out, tables);
                }
                Path tmp = path.resolve("opd.pending");
                Files.writeString(tmp, out, StandardCharsets.US_ASCII);
                Files.move(tmp, path.resolve("opd.response"), StandardCopyOption.ATOMIC_MOVE,
                           StandardCopyOption.REPLACE_EXISTING);
            } catch (Exception ignored) { /* Closing or unstable frame, no partial response. */ }
        }).start());
    }

    static String encode(String text) {
        return Base64.getEncoder().encodeToString(text.getBytes(StandardCharsets.UTF_8));
    }

    static final String DAY = "(?:[0-9]{1,2}[/-][0-9]{1,2}[/-][0-9]{4}|[0-9]{4}-[0-9]{2}-[0-9]{2})";
    static final String BIRTH = "(?:birth[ .-]*date|date +of +birth|d[.]?o[.]?b[.]?|born +on|birthday)"
        + "(?: *[(]? *(?:dd/mm/yyyy|dd-mm-yyyy|yyyy-mm-dd)[)]?)? *[*]? *[:=]? *";

    static boolean birthday(String name) {
        return name!=null && name.strip().matches("(?i)" + BIRTH);
    }

    static void send(Window w, Component c, Rectangle r, String kind, int table, int row,
                     String name, String value, StringBuilder output) {
        if (value == null || name == null) return;
        String window = w.getClass().getSimpleName();
        if (window.equals("AdmittedPatientBrowser") && !kind.equals("cell")) return;
        if (window.equals("PatientInsert")) {
            // The basic form uses ordinary labels next to fields. Preserve
            // only the geometry needed to bind a complete rendered date.
            if (birthday(name) && value.strip().matches(DAY)) {
                name="Birth Date";
            } else if (kind.equals("label") && birthday(value)) {
                kind="dobcaption"; name=""; value="";
            } else if (kind.equals("label") && value.strip().matches("(?i)age(?: in years)? *[*:]?")) {
                kind="agecaption"; name=""; value="";
            } else if (value.strip().matches(DAY)) {
                kind="datecandidate"; name="";
            } else if (!name.matches("(?i)(code|patient code)[: ]*")) {
                var inline = java.util.regex.Pattern.compile("(?i)\\b" + BIRTH + "(" + DAY + ")(?![0-9])")
                        .matcher(value);
                if (!kind.equals("label") || !inline.find()) return;
                kind="text"; name="Birth Date"; value=inline.group(1);
            }
        }
        Point p = SwingUtilities.convertPoint(c, r.getLocation(), w);
        output.append(w.getClass().getSimpleName()).append('\t').append(kind).append('\t')
            .append(table).append('\t').append(row).append('\t').append(encode(name)).append('\t')
            .append(encode(value)).append('\t').append(p.x).append('\t').append(p.y)
            .append('\t').append(r.width).append('\t').append(r.height).append('\n');
    }

    static boolean fits(JComponent c, String value, Rectangle rect) {
        if (value == null || value.startsWith("<html>")) return false;
        Insets edges = c.getInsets();
        int icon = c instanceof JLabel l && l.getIcon() != null
                   ? l.getIcon().getIconWidth() + l.getIconTextGap() : 0;
        return c.getFontMetrics(c.getFont()).stringWidth(value) + icon + edges.left + edges.right <= rect.width;
    }

    static int fieldCount(Container root) {
        int count = 0;
        for (Component child : root.getComponents()) {
            if (!child.isShowing()) continue;
            if (child instanceof JTextField f && !f.getVisibleRect().isEmpty()) count++;
            else if (child instanceof Container nested) count += fieldCount(nested);
        }
        return count;
    }

    static String label(JComponent c) {
        for (Container p = c.getParent(); p != null && !(p instanceof Window); p = p.getParent()) {
            for (Component item : p.getComponents())
                if (item.isShowing() && item instanceof JLabel l && !l.getVisibleRect().isEmpty()
                    && fits(l,l.getText(),l.getVisibleRect())
                    && (l.getLabelFor() == c || (l.getLabelFor() == null && fieldCount(p)==1
                        && l.getText().matches("(?i)(birth date|date of birth|dob|code|patient code|from|to|opd id|visit code|opd code|ward|ward name|active|status)[: ]*"))))
                    return l.getText();
            if (p instanceof JComponent panel && panel.getBorder() instanceof TitledBorder b
                && b.getTitle()!=null && fieldCount(p)==1
                && fits(panel,b.getTitle(),panel.getVisibleRect())) return b.getTitle();
        }
        return "";
    }

    static void visit(Window w, Component c, StringBuilder out, int[] tables) {
        if (!c.isShowing() || c instanceof JPasswordField || c.getWidth() < 1 || c.getHeight() < 1) return;
        if (c instanceof JComponent widget) {
            Rectangle visible = widget.getVisibleRect();
            if (visible.isEmpty()) return;
            if (widget.getBorder() instanceof TitledBorder title && title.getTitle()!=null
                && w.getClass().getSimpleName().equals("PatientInsert")
                && fits(widget,title.getTitle(),visible)) {
                var code = java.util.regex.Pattern.compile("[(]Code: ([0-9]+)[)]$").matcher(title.getTitle());
                if (code.find()) send(w,c,visible,"text",0,0,"Code",code.group(1),out);
            }
            // Radio labels can be used as captions beside the age/date widgets.
            // Observe their rendered text only. Never toggle patient fields.
            if (w.getClass().getSimpleName().equals("PatientInsert")
                && (widget instanceof JRadioButton || widget instanceof JCheckBox)
                && widget instanceof AbstractButton b && b.getText()!=null
                && b.getPreferredSize().width <= visible.width && b.getPreferredSize().height <= visible.height)
                send(w,c,visible,"label",0,0,"",b.getText(),out);
            if (widget instanceof JCheckBox filter && filter.isEnabled() && filter.getText()!=null
                && w.getClass().getSimpleName().equalsIgnoreCase("OpdBrowser")
                && filter.getText().strip().matches("(?i)(active only|only active|show active only|"
                    + "include inactive|include disabled)(?: visits| records)?")
                && filter.getPreferredSize().width <= visible.width && filter.getPreferredSize().height <= visible.height)
                send(w,c,visible,"filter",0,0,filter.getText(),Boolean.toString(filter.isSelected()),out);
            if (widget instanceof JCheckBox b && b.getText()!=null
                && b.getText().matches("(?i)(opd )?(active|inactive|enabled|disabled)")
                && b.getPreferredSize().width <= visible.width && b.getPreferredSize().height <= visible.height)
                send(w,c,visible,"text",0,0,b.getText(),Boolean.toString(b.isSelected()),out);
            if (widget.getBorder() instanceof TitledBorder border && border.getTitle()!=null
                && fits(widget,border.getTitle(),visible) && w.getClass().getName().startsWith("org.isf.opd.gui.")) {
                var code = java.util.regex.Pattern.compile(
                    "(?i)\\b(?:OPD|Visit|Encounter) (?:ID|Code) *[:#] *([0-9]+)\\b").matcher(border.getTitle());
                if (code.find()) send(w,c,visible,"text",0,0,"OPD ID",code.group(1),out);
            }
            if (widget instanceof JTable t) {
                int id = ++tables[0];
                JTableHeader h = t.getTableHeader();
                if (h == null || !h.isShowing()) return;
                // Only a visible scrollbar or a partially clipped row can signal
                // that this is not a complete OPD list. Never export hidden row counts.
                JScrollPane pane = (JScrollPane) SwingUtilities.getAncestorOfClass(JScrollPane.class,t);
                if (pane!=null && pane.getVerticalScrollBar().isShowing()
                    && pane.getVerticalScrollBar().isEnabled())
                    send(w,t,visible,"scroll",id,0,"","",out);
                for (int col=0; col<t.getColumnCount(); col++) {
                    Rectangle head = h.getHeaderRect(col);
                    if (!h.getVisibleRect().contains(head)) continue;
                    var column = h.getColumnModel().getColumn(col);
                    var renderer = column.getHeaderRenderer();
                    if (renderer==null) renderer=h.getDefaultRenderer();
                    Component caption=renderer.getTableCellRendererComponent(t, column.getHeaderValue(),
                                                                              false, false, -1, col);
                    if (!(caption instanceof JLabel label) || !fits(label,label.getText(),head)) continue;
                    String title=label.getText();
                    if (birthday(title)) title = "Birth Date";
                    if (!title.toLowerCase(java.util.Locale.ROOT).replaceAll("[^a-z]", "").matches(
                        "((patient|pat|opd|visit|outpatient|encounter)?(id|code|no|number|name|date|datetime)|"
                        + "patient|ward|wardname|department|departmentname|clinic|specialty|"
                        + "(opd|visit)?(active|inactive|enabled|disabled|status)|"
                        + "birthdate|dateofbirth|dob|dateandtime|firstname|secondname|surname|fullname)")) continue;
                    for (int row=Math.max(0,t.rowAtPoint(visible.getLocation())); row<t.getRowCount(); row++) {
                        Rectangle rect = t.getCellRect(row,col,false);
                        if (rect.y >= visible.y + visible.height) break;
                        if (!visible.contains(rect)) continue;
                        Component shown = t.prepareRenderer(t.getCellRenderer(row,col),row,col);
                        if (shown instanceof JCheckBox b)
                            send(w,t,rect,"cell",id,row,title,Boolean.toString(b.isSelected()),out);
                        if (shown instanceof JLabel l && fits(l,l.getText(),rect))
                            send(w,t,rect,"cell",id,row,title,l.getText(),out);
                        else if (title.matches("(?i)(OPD |Visit )?(Active|Inactive|Enabled|Disabled|Status)")
                                 && !(shown instanceof JCheckBox))
                            send(w,t,rect,"blocked",id,row,"","",out);
                    }
                }
                return;
            }
            if (widget instanceof JTextField f && f.getScrollOffset()==0 && fits(f,f.getText(),visible))
                send(w,c,visible,f.isEditable() && f.isEnabled() ? "field" : "text",0,0,label(f),f.getText(),out);
            if (widget instanceof JLabel l && fits(l,l.getText(),visible))
                send(w,c,visible,"label",0,0,label(l),l.getText(),out);
            if (widget instanceof JComboBox<?> box && box.isShowing()) {
                Component renderer = selected(box);
                if (renderer instanceof JLabel l && fits(l,l.getText(),visible))
                    send(w,c,visible,"selection",0,0,label(box),l.getText(),out);
                return;
            }
        }
        if (c instanceof Container container)
            for (Component child : container.getComponents()) visit(w,child,out,tables);
    }

    @SuppressWarnings({"rawtypes", "unchecked"})
    static Component selected(JComboBox box) {
        if (box.isEditable() || box.getRenderer()==null) return null;
        return box.getRenderer().getListCellRendererComponent(new JList(),box.getSelectedItem(),-1,false,false);
    }
}
"""

CLASS_SHA = "ce893e5cca2476c69e4840027a3ce8d13f20635cfd1a39bcc5bf7f18853efc99"
SOURCE_SHA = "bc0ebbeb1bf204361dc43185b0bd8c8cbbff2d71253d122e2b60b6afe7d55f86"
_CODE = (
    b"eNrNOml4E9e154wkjyxfwEgYEKsSCMgbJpCQRAaMbUwQtTHBYGIcJ8jSGCvIGlcaY9wq7WtL06Z72nSxu4a0paVpIZQnnNCk0IX0"
    b"JV3Tpluapk3XdM1r0zZhCe+cOyNZlmWH9773o/B5Zu6955579mVGj7380CMAsE65xQUK2FSwC3BAEULp7aH9oZpYKL63prX7di1s"
    b"IBStjcajxnoEm7+8XQXnOKA2IxGN7y0BF5SoIARMg+kIbrkej+o1PdGYVrMtZPQiKHoPQq2/OX9vbefEqfLmiRhq3URwqYCZ4CZS"
    b"EgNxhAp/IbjyHHzbB+LxUHdMq3XBLChTYbaAOTAXYR6DHKhJDkb5UL7uNKKxqBHVkggl0fh+fZ/WHDK0BMIcfyF85e0umAfzVVgg"
    b"YCEsyshkgLDUNISS2pprEFx7NaMpHtYjjGaB36IrB2SptVpbDD64QoUrBSyBpQhXZLkK94YSSc0guYTikVAi0miOiUjHzh2bbrue"
    b"OGmeAGwBEc8qLBOwHPwITqKlYchg9hb5J99S3tngggqoVKFKQDWsQJg7GdEI0zX5tEM3tYYw29/ZUD5Rm0zHSgFXwyoiO0lz/Qiz"
    b"/AUAVSCpOVv7I41aLJZ0whqEd/rrouX+ukB3NGH0dvpWVHdVREgvKb74KvUeX6VcSUU6V3TV6Xzp5kuqW0/EaT2eksuR0BAj8VV0"
    b"+rvqfBX0GInU9PXVDNG/VCRS3ddXLR/5woNIpLyzvKuunGA7K3hHZ2Ad35iT6wXcAAEEtS9khHtZoGUFjLp8NzvWWgHrYL0p/cZY"
    b"KEnAnnGMy0kS0AaoV6FBQCPLaEbeOsI02t8W7euPaVtDfZoTmkjW9ZG+qGFoEbL5qBY3GhL6YFJLMIU3CtgMQXJc7dUDoVg+gaZb"
    b"E4FOeBWCPUyidkILnWEhCsYJjeGC1dAqYBtz6szI0AnbERpJep0rq2/oeu3VVavu6Kyp7io0uuaOVOah2nxYNfZQ7oQd5B4NjNa3"
    b"kTTphHYyjVioWyNabqaliN4dDvUbUT3uhN0I4IRb2IXIFkJ7NdZkNO4b0shmTRUFuuqccCvto9Xsvj3EE5tJmFwnGpGndFtI/Gy3"
    b"qX6TYR8PyjsDvq4KJ0QQnmaIW7r/bYzO//8gcCLkCjkod0EP7FWhV0AUbqfoNubeCW2vdoBDKIU9Cq5qWO/rp6CKUO2fNEJP3FjL"
    b"B8QE9EE86yMUK1bn4uBo00bGSfFDK4CpxdxEmPrh1SokBCTBKEBqSwa5vScaj8j8REa9n8aGdsDg3QcEDMFryLT2JvSBfnaEYMH4"
    b"lII7VHidgNfDf2SyV2jQqNlOjkJwLIMS8sBmPRxi0yKQjBMz1DY9GjdkgnmjgDfBQQQR1uP7yYnkCsIW/xhwIwlVj5PV1eYjKART"
    b"4JQ74S0qvFXAXfC2jEhyeGkYiMZkbC4K9fdrLJQplDdxn8T/Dkb+TvaUxqkB382A72HA4FSAq+G9At4H93BAkgkDYdllEUVp8QPw"
    b"QRU+JGAYRijfjBcGAh6gvyBDfUTARxkEh4pJmR8X8AkeOQajEaOXZw4JuI9ninq16N5ewwmf4rqm1+iLreeIeVjAZzjSuZJGKGEk"
    b"d0WNXhccgc+pcL+Az8MXKNzmFgxbshpCKCbD4JBp5MZ2ptGcpJx2zDKp7O5mjnMuOArHBXwRTpCbMI4wG1YmLWZgeba2BNJwUoVR"
    b"AQ/CQ1alkQtABmch2MX8SkcIMv4vCXiYd0y3lneQW9wY6mfWvizgNJwxj96kMyMzc4nnqVqG+6qAr8HXTRQ82aKRasLE63J/HnTe"
    b"bguQkDwK31DhvwQ8Bo8Tg4WAyL2SUuMW/QUTKun5W/BtFb4j4Lusyhl5kia3j2k9BkM9IeD7Uv8JVrYLnoQfqvAjAT+Gn+S6dyNR"
    b"EIrG2V04wWaVmuSir7yzkEO64Cn4mQpPC/g5hyT3RBCyiGiyrVdn7ajwi3zLYRVsimqxiAuegWcF/Ap+bQq3PZqMUmG5XZbcs3N1"
    b"kY1CMlD9VsDv+Gg1mmzq6zeG2L+eE/AH+COZbw9jbtQHmIw546KOxWktG8YR+LOAv8BfTePdFkpIssedObZBhf/OlfUuirT6IBvX"
    b"s3x5QcA/uGRhM9ohg+5q+JeAF+ElGZVZlPX+5sK+UztRyYWY5krqKJwXcAEuWnGY/WeTnphAcwaxEy4hDMlELzOxbyx7U/K2crfe"
    b"nZpQBaR6EnpfytBTen/EF42k9pNSrBWekQ+DVIbLiy9OtVgqFDai+7UUBQ5jIGlWESRhRIEK2kwJN+gJGZMX5jl3t5yvMZdrVXQg"
    b"LC6wviNqxLSICeVCO6oCnSxzLirlGmv0WbbyP6t07PjeZss2KiAHaa9ldE/hdIEzOCjwdulvPDlToJsnmdzNZojEWeSIVLo0EtMB"
    b"n19WD5VcoSx14mzSLs+TunGuQC/Oo4mkzDfvzDE701hqp85+Y5qeaA/B4GQ2MuVMJvdQu4oLrBYmK5DtoUhUbxgwDD2uIjVuZeOt"
    b"s1cL72vQD6joy5NkfTfFKNK2udWFi+EFuuASgUvxKorK7EoJrUdLJLRIW/Q1Wp51boz2afEkVQ+1xbgcPq6iPzd8ZFd58ZALF2Kl"
    b"wCowo0mTbDkjNAsvOLGG/JxapLF6H68WuIqzV6lZ7wf3xvWE1kjNmhOpn9KkH5hm6tPjsaEUX3wZu6VI5ctdjMbDsYGIRgW2BZGZ"
    b"iESTkgxZ00rHSKZ8CS1MtkVVOJO8xInXUVqlTtxgS12INwgMMA8uiohajPTMTKzFdSquF1iHGyjpjKmuQddjWoiSmdPINpRl/t0F"
    b"ygInNnBdw2yxV5bX+bOkWg+aKbFUlmbqsHCjwKZMrJJtFN5IMtMTe1dEkz0rCNOKvQPRFU4M8muKTAvQum1jikOzkeK2lwKrlij3"
    b"0XxwY4odoJyr9CVdVKRb/nFLtxOprSqifb7gRhVb8pP/DibIhc3YKnAb3mQGfzm5WQvJMHFlXpgweNHaaMLUurCN0hBSE7VoakgV"
    b"260qMUtAWzihx2LbQnHy3ll4s8AOpA7LTVTUUzmeNPREa4/Vdo57W2O2qq9QpY7lDRfuxFsEdiG1ZbM4v1E9HA2HYubxDSFidF4e"
    b"o1uya7R7DzMYyk+fWQgCwEonUsApSso5FmmPwL2ZeqdRjw30xWUuJGlhVODtuM9M9KZozEw7J1u75qVakjDF1BTGBepIrYMzbLKW"
    b"HJ9Zx+UpOichMIlGLgktZCYxLnkLaVWqKgeutgT346CKBwQOITUuV77yFjNomxNsPMFXOIdYS+EdKr5O4OuR2p2FU0KTi+ZILE5X"
    b"NtHlUzCjxWIZQJYivlHgm/gctrCNWk9oIGZk1pmSNwu8E99iCsw8pj0UG9Dy3xBZby1K8C58m4pvF/gOpBZlyWUQQRxmPCx3Oqdg"
    b"25BXoUjY2omH794dDBasN4rx3fgeFe8W+F5837hXgdwycvto397aSt7qbs5f4pdj+H6BH8APUnFj6M36INFGsXusScqFLhgNh8kJ"
    b"Om8NVb+mi5F9WOBH8KMUdBNafywU1upjZCLX+y8nkRbE/nHEuX6/VSVxtcSlkFkZpfQBI7OgZcNjnZ8qJ1kqxfVUfKCvW0ukZKmU"
    b"rcIMynblmcJrrKAygbR+asH6eGHsUa6EY9F4NJxK9mvhaChmDKX8WUIuIwVkKrTMuxmLFL1nrBzkcSgeYepSPdFE0jw2SSkubtKW"
    b"HEjIe89ALMYP5Rx07hV4CO9jeeuD9ZmW3+PP79yp8MZP4adVPCzwM/jZTDcrZd0iX5Db+kLUzzr8ZGRBRvw5gfdzNOOSd7s+aIWy"
    b"ZvyCwKN4zJw3LZoDmZf27S4Yyrj//Qhv/KLAE/ifVM1nN2Y8pNwfDF6uRzfjSYGj+CDh6U+whrQxPOv8l4VkEjdy4ikr9fo5fZp5"
    b"l9N7vanSYEa3VkGU2pjRbZupWyc+TOm9O6aH92ncYOGXBZ5mETLHZupo7emhZpGbrxcY4KsCv2ZVKE2RqKSXpymzPEqq6DFr5tVI"
    b"3Ws7PoZQNWkvU+htNn5zQnWp93XrVF268HH4GSP+jsDv4vcouySt+ij7wmbCntpJZPZ9SgDmbiofGeeTAn+IPyLypWvwC9v/RUVe"
    b"oIruDJa3E8H4Vb78VOBT+DPLKLN69+Xlg+ZocpyFkSx+bhV7Y29BCMaFT4ON0f5S4LOcBaSiLFEEDa2vBH+Nv1HxtwJ/h79HWDDV"
    b"IbTMzWHebE6cX58nWQYtEOaDu3cXFLWKf8jjYQdFioQbEP8k8M/4FyI/JLWwTUv06Ik+1ua1U32iYvzafsJdUy/3MUGaWTw9h88L"
    b"cCD13kv8wVeAZvU8h38X+AJ/wXPId1hO/CcpiYvaBL9oTRol4MIXBb6E58hFElpSj+2nHOP3X+bHNxdewIsqvizwkgIU38aDbKIL"
    b"FUbTqRzRDC3Y03SAaMuplPK4381vD20ueF6xCcWuOMxPZaZtJmXm75xgsgTNLvO84hRKMbusM5o04wJN4nS+zKR6TZlGYlOmE48U"
    b"0ijOtDuVUhqQIPo1LeFU3JZU+OUoMVsMPmWWUMr4q5tzZ9tt9W2NwaCqzMl898oS3kobWuWHBZKE4hXKPGU+oRpMRA0t060MFuR2"
    b"svfek3+E62ye7OzCunEqCxGEqeskGWtSU5XFEzho1PuHTCzFyhXKlaqyRChLFepcfePhsp8as/DEZ/2O1pZg420tre1NVGM2v9KO"
    b"Wj5iuVD8jL90e9O25vrGptuabg627QhuvZElWCGUSqWKCqM+ne2wYwrRjZ/LF07OoQWFoyorMuYqddB0IKxZXNk21ndka7JcD6A2"
    b"gRoZ8qO4YRWjjobg9h2bnQr103f923wYIrumDNxHTckkr0yp95tGygnvawn1yyysKjfwS52C0U0htpVOan5LY6G+7khoqYV76dWT"
    b"+nH7ROCVY596CukyP4Y17ZfJs11V6q3XLYVBVKWRNDUxKhABDbpu8JuZ/hbN6NUjyVIomlGk3EiZUNkslLXKulJlC8Ji/9QE0JZm"
    b"3tIilPVKHY1aXco25SZV2S6UNmWH1YmZ4jV/HlDTLDmnU0M9FPb1xBD5SV/u6Ju5OrE2mURuJoehiLm0Wdf3DfRP/Upr3MYdQ/3a"
    b"/23RPHLqveUTVxtDsVgbxTiStAjGKdvI1wAc7FXrdwCqcjPCVZfFqKrstt5YTA5KvYwJDFfDalAA6G+uUqOsBFSulqObaLxqbKys"
    b"BkEZyQFFlIhn08xMGiHdHRUnAR8A/lesXKussZYXEwpG66mwPQzqKBQ3Vz4EMwBGwWMCO/ljlQU8D2wS1/RR8FYch8VpuCoN5ccs"
    b"uG0QsOCqQZFwsyvOEuI01LivTcN1w6DaD4Pddj+toHId0wTKrA2UaviVqbkV30NHlNC9x6ueBae36FGwP0AYatNQFyj2Frs3pmHT"
    b"MEyrdm+hhxFapLlmOXfMWzQKW4dhjlflE2+SJ7rcbYGiw3BPtXunBPJ6VQk0071rq7sjUER/6mEYyCwvMvd2yr0z3V05MDflop3m"
    b"vk0uHYaAt8gdorkRWOkOj4LGUPsCrgzCEq8rDTrT6R7YyrR4XfY0DAbUyqo0vLZiFN4QcHmdFoNpeHNpcRreXp15KCPYd5lPjswT"
    b"c3l3BoC5GRu4TsD7s2A0+HBmUHUCPpbzfC8/E11v3/VAVhVzweWCC7BABfWqRUtmX4BlKvTDOZhOin0RXrIUexcptojuWuVZEJXu"
    b"T6bh08PgsN1PDHx2a8UZODoMSytOw9GAw0sEP3AWZsv7g0B9Fj+d2sMGsMZeQRseScNXKtNwtsy+p/oEfJMv39vDlN43wU7cUDQN"
    b"L0CVCt/aQPer+F2pkz/yWGTdQ2Q56R62rSXEP2ipemQ9HVJmX3gIbqoqs68yyfnpCEiFOc7AM8Mw3+s4Dc+QQorS8Ms0/GYEig8i"
    b"HoZ5vP7kMLh5/cmAOp9l/Ps9aw/a8fClo/PHiFoMjkswDRwqPImqcj2SwV+A2So8tfgczH6RbJt/xvGYZdZuMmuVNj1F9P2pmaT3"
    b"ROUZeH4EHq/Mo1fPoXcYOpkYEmobE3PUJPZvkth6rxz8Xc6Mwj+HoYYfz1V8Cnzy4VFYVEmE2z9BOmBA98vScovl4Jjk5m6i4cgw"
    b"1FWehiMtVWmEgN1rP4P2Yajy2k+jfWt1GovOwmILz5wqHhNcsTzPyaNjlWl0NR++tNLdcSwrmatAvSDl8jKUSclcBI3kosLRl8BB"
    b"kjkPDeeAfzpHjZkpn6JTUAxlFBB6KyXf8yrPYMkIeAj7NPu9UEL3Uvsh8iJJsUMwxUws0WLK6jfDHArszIPqVSUPXV6VeJAyYy62"
    b"Wk5mRYs6r10ueB2SmZUe9LD38hQ7sMp+rA/D3IpKr8M9YLN5sMyrsutWjeKc8ai6WGjzR8jX6b5wGFr4vngYmliIi00CrjgLa/h+"
    b"5Qlc5nVII19mjct5fO99FCz5qJ02m7tD7uCDLIwDjGmhialiGHr4Xn0WbrXo8OCKNK4chq1ynqKUB1dLZa/jiWvHjqy2xpkjF/KR"
    b"Hlxjs8mdfLl+FGtzTu7IOZlO3CLvHqyX6Nfmoa/KQ78gI7wC2HM1det4TbWOV80GySU2enCTDDekqs2voKotY6piPpqHFWA+mgNF"
    b"1bZbVtj3dLauUXn/1oDT6zxLinOmcTsHaQ/upPiKu07jTs42Z4ml4jR2pvG2YbjCeuweJlWR95HgwmUqacvdwQfZ1rjKXIxUO4R3"
    b"e51lrjT2BiTmmLckjX0cfDDB41eXuR7EAQUCwivS+NrANO+0R8HFK2/gZ0JN0wdtNoXh3qpCYLp3OkcBvMY7naPADC/9Z9cvIflI"
    b"tPPlOFDqLZXJTaVEQ8/H8V1pvMeDH3J3pHHEgx+TaYpC4J9sTD7lnzR+YhQ/uWZm2Uwm/MgheMJbVDazzGVL4+cDbq/7BD5AqpQX"
    b"uHfPvbz3mNfhdVvswEc5CPGGNB43b+mAx+uRlrPE62HLmcWicru3lKl0SKl3Vo4NeGRoW0VwxNQsL/1nptxS6Qvyt8Hfec9hqPCW"
    b"evAhaX6L5UkjMEfCevBLDJxRx8GZFOAqDrrw8Mv7KDDIkE+OmQn5+MgIrJchFM9YdlbD9sMTX6HUz/evU7T04NnDYNnwKH5Dwltm"
    b"xcTXMEYZl81gbGLyZjw5s8cknk3x8WE279P4uEnFt8i8Gejb0hcY40ryBcJIdkkGkcU4z3TUJzIonRZKjoeUq66p5FTF8RB+wPHw"
    b"kTVFtjUqiaPoEMz1OsrUVQFnhddZVT2KPziokmB+l038WA9LFsFFTvxHVEidh95F5yF4HobOQ9d5iL5MSRebUcU2Sm4BFXdeAIUy"
    b"8JUEehF8KqZUvOsiXGtG9wvgpvJh/gWYQSCVBCIuQC0trXkJll2ihFiiwvMS8k5VCZjnWcgJMaXPc5xRKRlMBAO4BHWgFtgPz/Dv"
    b"tc3p1CWqOicBsmeBiMRzMGP1Rdiu4uM0xUfaczfxYfPBOR7Pk1aK56U8aEpk38XvWaXIei686e6vSOOPR8BFt588Cg48xg+n8OmO"
    b"k/gMPf5CsdkexF8VwVjWtIMyHUtd3KNla3O7xOU5hc91lEYqHsI/ApzEv6bxb7I2J2DqzqwK43bKoMV0L6nw4D8exH8pMIrnOaad"
    b"gjs7TirYMqooW6sfWUPll6PMUUbZ9Eh1mWOVtEOlSLrz+9hUZaXN0VFR5eTrvKosukcoAKoy45HHmYCZmCzh2sfPsWOrZmIageXs"
    b"H6cg1SFTgcJhUik5qQiPMsOWDaD2L7lovZVMn4CrvE62VQfZ6s4KjzJTMrS1uuq44rE9rMweVebuqqb5BXLe8bCyqMN2XPG1ddiP"
    b"K8vaRpXyXVRAtjwgO5sZWKxUQykWybsp63XgKr3EZaUKLlXZIDXZYFZwc0i5F2AWWcnyupfA/SLb5HWgmIBAlV41d1kbubuh+1aw"
    b"KU3KJvrjp6DyKvrbKStWBSpgntJOzdYupUPpBO//ANFjzQ4="
)


def install(session: Path):
    bytecode = zlib.decompress(base64.b64decode(_CODE, validate=True))
    if (
        hashlib.sha256(SOURCE.encode()).hexdigest() != SOURCE_SHA
        or hashlib.sha256(bytecode).hexdigest() != CLASS_SHA
        or bytecode[:8] != b"\xca\xfe\xba\xbe\x00\x00\x00="
    ):
        raise EpisodeError("opd_observer_pin")
    output = session / "opd-cells.jar"
    with zipfile.ZipFile(output, "x") as archive:
        for name, payload in (
            ("META-INF/MANIFEST.MF", b"Manifest-Version: 1.0\r\nPremain-Class: OpdCells\r\n\r\n"),
            ("OpdCells.class", bytecode),
        ):
            archive.writestr(zipfile.ZipInfo(name), payload)
    output.chmod(0o600)
    return output
