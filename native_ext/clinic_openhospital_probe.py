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

    static void send(Window w, Component c, Rectangle r, String kind, int table, int row,
                     String name, String value, StringBuilder output) {
        if (value == null || name == null) return;
        String window = w.getClass().getSimpleName();
        if (window.equals("AdmittedPatientBrowser") && !kind.equals("cell")) return;
        if (window.equals("PatientInsert") && !name.matches("(?i)(birth date|date of birth|dob|code|patient code)"))
            return;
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
                        && l.getText().matches("(?i)(birth date|date of birth|dob|code|patient code|from|to|opd id)"))))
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
                    if (!title.toLowerCase(java.util.Locale.ROOT).replaceAll("[^a-z]", "").matches(
                        "((patient|pat|opd|visit|outpatient|encounter)?(id|code|no|number|name|date|datetime)|"
                        + "patient|ward|wardname|department|departmentname|clinic|specialty|active|enabled|"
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

CLASS_SHA = "eca604ed7848e4f8f1452e895fecd8019061d078cc15891db72b5c11c552c5f8"
SOURCE_SHA = "c911ef6a0b6ec53e5bd99a96a76fd3581f69c6ce9c5876d0479d48663a93b31d"
_CODE = (
    b"eNqdWgl8VNXVP2e2N5lcSJgw4AOUqKiTjSAiaoJgEoMOTQiSCCURyTDzQp5M5sWZFwI0LW2lttrS1qVL0loVpdhiKyAdg1YKrUJF"
    b"2++rrd30a2tbaze7L4osPee+N5PJZBL5Sn685d5zzz3L/yz3JcdPP3kIAK52TPOBA5wKuAS4wYNQfEt4U7g6Fo5vqG5Zf4sWMRE8"
    b"i/S4bi5GcAbLVingHUXUaib0+IZC8EGhAkLAJJiM4Jfzcd2o7tJjWvWKsNmN4DC6EGqDTblrazvGDpU1jeVQ6yeBiwVMAT+JkuiL"
    b"I5QH89GVZfFb2RePh9fHtFofTIWAAtMETIdzEGYwyebqZL/Om/L1RlOP6aauJREK9fgmY6PWFDa1BML0YD5+Zat8MANmKjBLwLlw"
    b"XtomfcSluj6c1BYuQPBt0MzGeMSIMptZQVuuLJI59mxtAZTC+QpcIOBCmINwfkarSHc4kdRMsks4Hg0nog3WOwnpvrFt6borSZOm"
    b"McQ2EemswMUCLoEggpdkqd9isnrnBcdfUtZR74NyqFCgUkAVzEU4ZzyhESZr8qnNsLyGMC3YUV821psMsXkCLoX5lhwNsXCS5CgJ"
    b"ZtPKQSJdAJcrsFDAFUDKFeXMI0yi9a16T29MWx7u0RCmBvNs6IUaEqYu2qObphYlUOha3KxPGP1JLcFGWSTgaiBAe7Rb+8Ix4hrI"
    b"9rGF+9qydi9cg+CKaLGYF+ppa5tRKE5sTC9ci7AguEQvC67XE2Z3aZTgMsCXUqOrVA4NRI31A2yhgV5rZSm/lLEESwVcB9cjKD1h"
    b"M9Kt5YqQDoN2HyyDdynQJKAZlqcDK9xvVq8kEYkyRiYoJJM0GRHawqCY8KcNwlQrDD1uSuyvEHADrEQQESO+icSXMwjLgiPEDUZP"
    b"rxEnMWtzGeSjybNLG9yowCoBq+HdFDa52tT36TEJG0+4t1eLRxGqguNG/th1kn87M+/gYGqYmHAtE97MhKGJCDshrMB6AREgcbwt"
    b"vdEGcnaSgSGRjXDxWYlI8dsFGxToFqDDLRQYo02DgJvpf4ipYgJ6mAS3FJBrDQG9/Obu16NmN48kBCR5xNOt6Ru6CWV9nIC7zZ7Y"
    b"YsZNv4DNjBtf0gwnzORq3ez2wVZ4jwIDAt4L7yPYZ2e2ZRl/IRQQTBi6ZnbosYzWYK0C77cBllndFF6vxXywDT4o4DbYTnBlHhGG"
    b"WTru0rQ8WlsIt8OHFfiIgDvgTjslZhMQ/GwGq1lfWVFCzP9jAnbwisn2dJu22bwu3MuqfULAJ+Eua+ulBisyJVt4HqplunsE3Auf"
    b"sljwYLNGromQrpcEc6hzVtuExOQz8FkFBgUMwedIwXxEFGxJ6XFb/rxBS36+D76gwP0CHmBXFuVYmnJKTOsymWqngIek/xPsbB/s"
    b"gi8qsFvAI/Cl7GBvIAnCepyDh/NfxqlJrk5lHfnC0wd74FEFviLgq/DYaF4jiNCTrd1Gv0zd5Il2Bfbl4ocdsVTXYlEf7IXHBRyA"
    b"r1kmXqUndaqDK2WHMC3bI5nMVMvJ6wkBwyyAoicbe3rNLRxzTwp4Cr5OIO5izg1GHwszfVQmsvWtZXhshUMCvgGHLQivCCek8KP2"
    b"HFmgwDezLb5aj0eNfobY43x5VsBRrisMJlaNpfm2gOfgODmlS2eD1gWb8kdQ7VhX51Oac/Y2eEHAd+C7dm7mKFpqJMbInGbshf9F"
    b"aPgvSslAV8LoGTCNAaM3WqpHy9hWLwr4PvzAslW9kZAZ99ycYF0vx6utaTLZDxFm55lv082YFrWofPAS/FjAT9h6XMPlHO/3OKP2"
    b"kBf+D4Hy089zWqtlK6hq9xMHG0R74FUBv+RQZyYyinjw1wJe40EW+no78b1O4dURXNtAetaUBjvmVV21tqKso2ztHB/8Dn6vwB8E"
    b"/BHeSBca2aAktA3aZm4CqXGjZKNEyMQ6l8gJKs3YhbW8wZ8F/AX+minQZMTLsnlwv9RK3QPVCS0Pp2ZrEXH6O/xDgX8K+BcHwfRx"
    b"6CT44lEvvElPJuHSCyfoiVVnDicFnILTlCU2JIy+Xs46obxdViflV0R00NKkLLA7smLKioTaicv9CIzH8g+FxguACUfSxZaODujK"
    b"LTBt3Ev70IkegQp6rdQiB6/XwhK6F+RA1+RJe6FFU+tDH6U6LKTOdmJKBSfZPsgI0BpJGLHYinCcDD0ViwQW4xQSkqSoI88mTSPR"
    b"0mV3nqOOLla3+g590UhW8qHAEoFTMUCFhbMndWB6JByztq8Pk6IzchRdlpmj1dNZwXNyk3OGgghwhsCZjDFK6o3yiBL14rnUOyQl"
    b"Edt4tsDSdJFtMGJ9PXGZesl8eIHAC3GOVV0sW1mJfXoGaTmZnUxOgb8MLxEYxDKK5oila3J0Ih+VFmmfCoGVWJUtQjNhPMZ9Vj43"
    b"S99l0dUWYjXOU/BSgfPxMgLHOy+xcoo1wGgKvcM+pNrluFDBKwReiVdR6pyQmpqRLIvF6cqYvWQCZai/TBOyFbFW4CLehyF3rdYV"
    b"7ouZ6XmWZLHAJXiNZTBrm1XhWN+Yc499ZCnEemxQ8FqBjbgU4cKzEII0TIdc9nBWl3BNTkGUtLVjN29vD4XylrcCvB5DCi4T+C5s"
    b"GnVQ5lMLp2fXypaWNrJBU+4UH2FxucAWXEG11DSajH6SjY6hI515NnW+oyDSocfTcXO4autaZtYm8EZcRb1HQuuNhSNaXYwgcmXw"
    b"bFJbXu500vlrMGgXZS7OXIsHNlF3RE99ZnqCzxMUa1qibElQj1qVPG4MxPt61muJgTgdZQcyRd/Ue7SydJ0f6KdTv7xYRFov9f09"
    b"PDHyKGciMT2uRwaSvVpED8fMLQPhiKlv0mhnmQwGZBuR2cPoGmkr+D0cj/K2A116ImnxS2oU0tamyb6EvHf1xWL8UMbZpF1gB97E"
    b"hjT669LHyZJg7qmQGji8Gdcp2CkwjOvTZyNpxGb5XcjZE6bTkTtI6Akx46hAjdMUt04rjX47Rzlxg8Bu1K1xC6qcoVRa1543R/Fp"
    b"Sua9mMAepFAtyixMQ78sGAqdbag6sVfgrUirinoTbHpthM/VwbNiMk58KEh6BEY3nd1aZGO9sdmHSdwksJ8Tu4+6dS1G6mlRH27B"
    b"rQq+R+AAvpdy0IhJ6w0jRs6khGxmvsoEgu1524W9uE3g+9nUbBmrmLR0ddERhZv9Z5ngNoHb7b0bo7rUi4dnePHD5LIuq6frxDsE"
    b"3okfpZEYt7oIleP20Hlj6E4FPz7GAkbPekNaYAc8ynvcJfBuvIcUS9pGyHR1Y9bU5u+ykU6HBdZq3Ygzz88I/CwOktwyXrkH/3/0"
    b"S3l6nI5Q2SoSGG/jy+cF3odfsHGcgUppTm1o0pOjQEloeMD26MgxnGh8eD84me1DAh/miiB9ZpsiZGo9hfhF3K3gIwK/hF9GmDXR"
    b"JjTN55Kc0aycvzjHskyaJ+WH2tvHQfSjOTq0UXJJ+AHxqwIfw70kflh6YYWW6DISPezNyyf6mMv8tU3Eu7pOrmOBNKuz2oP7Bbjx"
    b"cap3wdA7ULN79uDXBKb4W7dbfkTx4jA5ibL23AQ39EmzEHz4pMCnkI6oSkJLGrFNVG+CwbP8TO3DQ/gNBQ8LPIJ0Fi0ZTbKULtQk"
    b"TabWRDO1UFfjZpItq2vK0b6dP2Y5fXAEnxV4FI9ZH5UtbCZlF9AxBrJEzSFzBI8LfJ6j16sn62Qx8MEC/I7A76aPwPwJ1Yt0+Cw2"
    b"Ehvm6smuuWyGDX36XC++aBuFP9WRrgVQij8Q+BJ/nvbe2LqurrUhREX9R+kPxBm5W2hBS6+MMDLETwT+FF8mVv0J3dTSGak/r7Lj"
    b"Ha/G/1rd0TTe3vld40U6pQrL1UnCalJT8OdjNGgwerdYXArwVfylgr8S+Gt8jWJ3NF3mm3yGnvSsa2tpDjWsa25Z1UjtZtM7rajl"
    b"LV4X+FvmX7yycUVTXUPjusZ3h1rbQsuvYwv+XuAf8I/UI/UYDMM1E5hu9FiucbI2zWscBf+URqv0QePmiGZrpVDF66HufpwPXtRO"
    b"TSLVIhubw72y6in4dz68508N/0RwdIRI21i4Z300PMfmPefScYNg1VjieSPn8XyWyE0AjZtk8aEj6Nv2B4r8JAqeojZ0bEiRAFRZ"
    b"zaSZCPc2a2a3EU0Wg6fI46BzUKfDIfBf+O9iBx1vZwcnFoCWeHiJIvBNfIveCnwOn6NQcQjhmOSYbB9pLPNav4WqbpKa067hLsqZ"
    b"RmILoawn++2FbJ/Yiywhrye4UbqZ02QYG/t6Jz6tj1rYtqVX++8mrS0nXls2drYhHIu1UoYgS4tQnFK1PGBzplTsXzcpDj/CRWel"
    b"qOKYan8LGJ+UDgUWMVwKneAA/lcIyL8EpesJeptCd6S7u/wJwH2SoAD/jH+xp2fTIl5WUu58GpRhKGiqeBKKAIahxCL28m8VbOIZ"
    b"4JS8Jg+DWr4fZqfgohSU7bXo+JONTfcq0RXS/RlVOQpe1XMMXPvKU1CdgstqCtQC/1UpqB2ESVX+JfQwRJM0VifHJqsef0MKGnmw"
    b"ojIFofJhaKnxqV57eQpaiwtSsKYq/RBwpeAm68mdflI9w7AuTaAq2S++A6BlyOhlY/ql8gDEs55v5WcfPa9mKyD+VdrV5YOTMEsB"
    b"ZSqZ5Tk4bqt7B1nQQ3et4iiICr+Zgk2D4HY+SjJvWV5+BLYNwpzyw7Ctxq2SjB84CtPk/SB8iBp/evpo525wORe6ymnBx1Nwd0UK"
    b"Ph1wdVYdgM/z5cFOFu4hUFxM9mhGHj94JuFJqFTgvmvofhG3U17+JG2LdS+J5aV7xLmIGD/cXHloMW0ScJ27E26oDLjmW+J8eQg8"
    b"u6FGdR+BvYMwU3Ufhr01HtWTgv0pSA1BwXbE3TCD53cNgp/nd9UoM9msBzsXbXfh7jOPzRwRaja4z8AkcCuwCxX8GxJcTsI0BfbM"
    b"PgHT3iRcernHtiREP+FEoUUvk3xPN5H1Xqw4AkeG4PmKHHmNLHkHoYOFIaO2sjDbLGG/JYWtU+XLM3JkGI4NQjU/Pl++C0rlwzE4"
    b"r4IEdz1APmBC//8Q2AahQL7sldrcRTJsHYQlFYdhazNB8Hs1LtV1BF4ahErVdRheWk7Y+9FRmG3zmV7J70T3U7mfl9/2kvwvN+0+"
    b"M8//yt6MZS4C5aS0y2kISMucAo3sosC2t8BNlnkb6k8A/10C9fKWfVzHoQACAM7bK6TeM0iynw1BCb39wvUgFNL9V66dHCkssbOc"
    b"JWZhSRbLVqlBji0X66CoitShQ1VIB8tmpEWTHVd2+F2tuuSE6pbKzPX/Zhh+K0dS8CfmkYK/DcL08grV7f+30+l/S1WI+9uVw3CG"
    b"bITOQTxONkJnjafKedNcV2dHy0KFlqO7xqt6j0Kh6k1hAcd2CQqKUpx8GAVnhKNk24IU+lM4bRDOtx/VQZhWTg51l+CsgOL0v+J/"
    b"hTdyLvQFfMz0vJ3YoXoDvhSeXyM5X6QWpvBixjMu4vfygO8gznVAjVBFChfUTFInHQMfz9TwM7Gm4audTgfT1SlQM1mdLIF1Wp3M"
    b"wCpS6YfRVEjWkGHymnyvKVaL9+N1KWwuwRv8r6SwtQRXy6RFJN90ssiUuVK4ZhjXLpwSmMLCRnbCI6onMCXgc6awq8av+g/gLarb"
    b"usCtnQ/y2ttVt+q3VYAkY5kXpHCjdTNqStSSI5gchAvVksOYrJnK5vH7lwQU2qRYnZrCvmHcLL1RIhWpJjpSZKpKP6yIX7pVzV0G"
    b"z/Ca7VMI/W3bfbj79IP7GPKUD5oZ8lY+wPcNwWIZX/gBGx/VDAQe+OAgSC0/RKFUgrfvBgkP9vBHJL0NEBZpHnOUQWtFqsVpBnMq"
    b"wY+NLLJkYlTtGIQWRtUOS4xPDMI1TPRJC9OSpcIsCWLk21yW96ZZem2WHC2UyRZUcCKT0fIwR8uhhR7nQoVM4tkJ56jugDK/xluu"
    b"eiurhvHT2xWyzOuZSoDzYdZ5cIorwVYFlr0NXacpC6OTEh4XiBoFxUlwUEq+gGZPQamClytYf4r/IoTDXY5TLigiigqiIOJamnkL"
    b"LjtD+bFQgSOSrk3Bf1gb2KyJLWXTE5xgATxjyQDOwBJQ8qyHvfy3UdbwsjOUXMYhcmWISMATULTgFKxUcAcN8Zau7EW82Uzwjuaz"
    b"y874PJVDTXntbrzHrkyLZXcCECxP4dAQ+Oj2uWN0+N3LD0/h/WuewAfpcafD6TyIuzwwkkRdQN1lsY8b1UwD45K8Sp7CPWuKo+VP"
    b"4lcAnsB9KTwgGxgiphbVLjhltHEBDT5fXoJPHMSDDhjGpzkfPQVttOm3mofxmeVVhxZSNXYH3AFKrrdUBdzzLeB9W4ZlK2NTdjIy"
    b"sz0nBxerimxqhih5KTKXDsF0ixBfKEEqMpsk3TTX131rnM4WwiqxrFS9DC43getTJND3pEDLqyr34/edT+MPh/HHq6to/BU57n4a"
    b"f7bGuR9/0brGtR9/0zqMv1tN/UDzPtm+FcFz+AYUw1F5t2y1CAqKz3CXoABh54T0xEmrIE8n55yEqeTlS94C/5sMqSvAYdEBYe0N"
    b"IPyeJh7TwOHwghPPUGt3hp8cToeb/hfJ/sMB5TDDUQwFjimOEkcA1P8AX3Nzrw=="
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
