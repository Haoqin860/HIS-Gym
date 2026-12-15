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
        if (window.equals("PatientInsert") && !name.matches("(?i)(birth date|date of birth|dob|code|patient code)[: ]*"))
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

CLASS_SHA = "acab9ecfe21ec35d9f1dda19ac64df179f36b40f39766f7c70a527d514a2f7f2"
SOURCE_SHA = "230e4d170a8465ed1d551bf592497c374d4e22e694e70c254529a7e5d0782d02"
_CODE = (
    b"eNqdOgl8FOX17+2R2Ww+IGwIMJyRQ3ZzEERFySKQhKBLE4IkQklE2OxOyMhmJ+5OCNC09MC2trWnPYK1VZTSqq2IdAkeFP4q1KPt"
    b"v/ZvL+1hL3vY2x5ySN/7Znaz2Wwi/ya/zHzzfe9737uPmTz75qPHAeAaR8ALDnAq4BLghgKE4pvDO8LVsXB8W3Vzx81axEQoWKbH"
    b"dXM5gtMf2KCAZxhQi5nQ49uKwAtFCggB42A8gk+ux3WjulOPadXrwmYXgsPoRAj6G3P3BttHTgUaR2II+ojgYgETwUekJHrjCOX+"
    b"fHCBLHzre+PxcEdMC3phEpQqMFnAFJiKMI1BdlYn+3Q+lK83mHpMN3UtiVCkx3cY27XGsKklEKb48+ELbPDCNJiuwAwBM2FWWia9"
    b"hKW6LpzUllyB4N2mmQ3xiBFlNDP8Nl1ZIPPs1WAhlMElCswRMBfmIVyS4SrSFU4kNZPkEo5Hw4lovfVMRLpvaF295WripHEEsA1E"
    b"PCtwqYAF4EfwEC11u0xmb5Z/9C2B9jovlEOFApUCqmAhwtTRiEYYr8lRq2FpDWGyv70uMFKbbGKLBFwGiy066mPhJNFR4s+GlZME"
    b"egVcqcASAVcBMTchZx1hHO1v0bt7YtracLeGMMmf50AP1BAxtdFu3TS1KBmFrsXNuoTRl9QSLJRlAq4BMugC7ZbecIywlmbr2LL7"
    b"YKDNAysRXBEtFvNAHR1tIwrFCY3pgVUIS/0r9IC/Q0+YXWVRMpd+vpQZnWVyqj9qdPSzhPp7rJ1l/BBorynbXM5krBZwLVyHoHSH"
    b"zUiXlktH2hfavLAG3qZAo4AmWJv2rnCfWb2e6CTIGMmhiOTSaEToHIMcw5eWCkOtM/S4KR1gnYDrYT2CiBjxHcSDXEFY4x8Crje6"
    b"e4w40RrMRZAPJs8prXCDAhsEbIS3k+/kclPXq8ek7RSEe3q0eBShyj+q+4/cJ/G3MfJ29qj6sQE3M+BNDBgaC3ArhBXoEBABIsfT"
    b"3BOtJ40n2TqkeSNcelEkkhN3wjYFugTocDN5x3DRIOBO+gsxVExAN4PgrkJSrSGgh5/cfXrU7OKZhIAkzxR0afq2LjK1Xo7CXWZ3"
    b"bDnbTZ+AnWw33qQZTpjJjbrZ5YXd8A4F+gW8E95Ftp8d3tZk9IVQSGbC9mtm+x/TaE0GFXi3bWCZ3Y3hDi3mhT3wXgHvg71krowj"
    b"wmaWdr40LM8Gi+D98AEFPijgNviQHRezAcj8bAQbmV+ZVkKM/yMCbucd4+3lVm2neW24h1n7mICPwyeso1cbzMjEbOJ5KshwnxJw"
    b"B3zaQsGTTRqpJkK8LvDnQOfstgEJyWfhcwoMCNgHdxKD+YDI2ZJS4zb9eZ2W9HwXfEGBLwq4m1U5IUfSFFhiWqfJUPsF3Cv1n2Bl"
    b"e+EAfEmBgwK+DF/JdvZ6oiCsx9l5OAhmlJrkFBVoz+eeXngAHlTgqwK+Bg8NxzVkEXqypcvok/GbNNGmwMO59sOKWK1rsagXDsEj"
    b"Ao7A1y0Rb9CTOiXD9bJMmJytkUxkCnLwOipgkAlQ9GRDd4+5i33uUQGPweNkxJ2Mud7oZWKmDItENr9BNo/dcFzAN+CEZcLrwglJ"
    b"/LAzhzYo8D/ZEt+ox6NGH5vYI3x5WsApTi5sTMwaU/NNAc/As6SUTp0FWutvzO9BwZGqzsc0x+w98LyAb8G37djMXrTaSIygOY3Y"
    b"A/+LsOu/yCf9nQmju980+o2eaJke7d9BSrFXeEYO+qh0kJeyOGXN/nDE1Hdo/RQ+zN5kOh/thhcEfA/+z5JwnZGQcXpmjot3yPlq"
    b"a5kE/X2E2XnWW3UzpkUtKC+8CD8U8COWOad/ucbnPcK2ftwDP0GgqPaznKpszTpK+H2EwTa9B+AVAb/gAMFIpO/x5K8E/Jonmejr"
    b"7HD5Kjllu39zPbFeU+ZvX1S1dHNFoD2weZ4Xfge/V+APAl6DP6bTk6xtEto2bSfXj1TzUYhSIqQYnRPrGPlp5MYgH/BnAX+Bv2bS"
    b"Ognx8mwcXGq1UOFB2UXLg6nJ2kSY/g6vK/APAf9k15kyCpw02XjUA/+mkUnW7IEzNGLWGcM5AefhTYot2xJGbw/HqlDeAm0rRWVE"
    b"dNDWpEzLt2d5ouU/wbGLhCHjH4k/FBrNbcacSado6jrQRbQPd8kuLbK9ztjpRSc87UGFNcXOwzYfWOG3TVyP2wNNlu3R/qielIMA"
    b"7cNCgV4sohzFISWhdWqJhBZt0XdrOV66Su/W4kmqrIKFOA4MBcdnB9PMKi8mGO9EgT5WmpdiqxYjwWhRL07CUgUnC5yC1H9MHOK1"
    b"zjBiWphszmNmCulSf1teNV2B0wROTwcvroA9OJPoNxLbFurJzoXE/MJtvfpCD87mXovkcWOHf0VN87pV/RyrzX6u3SnSaolAGc2H"
    b"VvWzoQTKyttr5m4uK0+7yo0dHryESg7aVxZapeDc3JqglWXoxTk4X+CluMDKBnLyOi0s48acnLhh8qK90YIJejFA2QnLqSMZG1LB"
    b"StsBMgS0RBJGLLYuHCcrn4QLBVbjIiKSqKglt0qaRqK50+4YhrWcVpfxFqXsUCLxYgUuFng5Ujc3iRMeFc16JByzjq8LE6PTchhd"
    b"k1mj3UuYwaty82kGggBwqcAathXKww2WjXpwGck+KYFYxssFrkjXRfVGrLc7LrMliQ9rBdZhvVUQWLKycvGUjJvnJGMSOUXdNbha"
    b"4LVIJaQnYvGaHJ57h2UyOmeNwLdhYzYJTWQ3MS6N86lZ6i4LLliEa7FZwXUCr0fqP+a89RYroFsTbE2htziHWGvFGxTcIHAjUucx"
    b"c0xocsAsicXpyja7YAxmqCVIA7IUsU1gO5/DJrdK6wz3xsz0OlOyWeBNuMUSmHXMhnCsd0S/areaRRjGDgUjAqNIMHMvggjiMO1y"
    b"2dNZhd3KnBpGwgZHHt7WFgrlrUgKcRt2KagLvBm3D3vBwY0m50bX+ubmVpJBY+4Sv3rAboFxNKj8MY1Go49oCyezmqls6HwtPN5C"
    b"TtB+U7hq92ZGlhRoIrVB3oTWEwtHtNoYmcjV/ovJK3mx9yFO9fvtOorrKS6WrNqp3+g10wtaJl6u8FNtJYupuNEf7+3u0BL9spjK"
    b"1Gkm5YFAujQbKrksIK2HWrVuXhgaypVITI/rkf5kjxbRwzFzV78/Q8hFpLF0DdcvC8QMKUbnUMHIz+F4lKnr79QTSevYpEaeb9GW"
    b"7E3Ie2dvLMaDAAedXQJ34ztY3kZfbfpFQYk/t9+n0hzfie9ScI/Ad+N70l2vlHWTfO3n7A5T3+v2k5GFGPH7BO7laMZF8Xqjzw5l"
    b"c/D9Aj+AH7TmLYvmQKbSvra8oYz7ZBkePyzwI3g71fuZjWkPCfhDoYv16Dn4MYEfR+oxJ/QkWEPaEJ5r/BeFZBQ38uCn7Fzs53xq"
    b"JWIuUWotlYbSurXDf/+qtG5bLN16kDpapSNmRLZr3ILhZwV+jkXIHFu5pLmzk5pKbs+eZoA7BX7erj8aorqkl6eXevCLpIpOq57e"
    b"ivcI3I/30kyMmxOEylG7nrwutF/BL42oyozuDkNWZQfgQT7jKwLvxwco0STtQihTUY/YExxFfF+lXGDtphqLcT4k8BBSl+qWXoJQ"
    b"//+pVfPUl+2hwAYiGO/kyxGBX8eUbZ8ZEyjLSQ2NenKYsQUVHLSruqEXJwTjxaPgZLSPCXycE4LUmS2KkKl1F+Fx/IaCJwSeRGpa"
    b"Z4x1CC1zJ5kzmxXyl+dIlkHzRPxQW1teUSv4VA4PrRQ0Ej5APCXwNH6TyA9LLazTEp1Gopu1eeVY7+AZv7aDcFfXyn1MkGYVVk/i"
    b"swLc+BylO3/oLaBZPU/itwR+mz9RuOVrLw9Sv1zEBW+Cm6mkWQRefEHg95A6WCWhJY3YDko3fv9Ffl3w4vfxBwr+UOCP8McU6oaD"
    b"rKYL1UjjqTLRTC3U2bCTaMsqmnK4b+PXj04vnMSfCPwp/sz6FmDZZlIWAe0jTJag2WVO4i8E/pK916MnrRDhwV/brPIrU+KgEMrw"
    b"VYG/5W8FnhtattS21IdCCv4+/bY+Q00zbWjukX5D7L0m8I/4J0LVl9BNLd1r9OVlYbSGdfRPB+2No52dX+Ae/As1nZYCk2SBSU3B"
    b"v43goN7o2WVhKcTX8R8K/lPgv5Ca3bLhcJkPJBl44rO2tbkpVL+lqXlDA9WQjW+1I8hHnBF4lvEXr29Y11hb37Cl4e2hltbQ2mtZ"
    b"gucFvokXqPDpNti4No0huuFzucLJOjSvcBQHpm1Q6qBhZ0SzuVIoP3VTyT7Ki8cN1A0Qa5HtTeEemaMURwG/Dsnr8A4PgqM9RNzG"
    b"wt0d0fA8G/e8y0Y17Q0jgRcNveHIJ4lct27YIVPKBsUx3n7lkx9EcRRTbTnSUYgA6pnNpJkI9zRpZpcRTRZDwYQCxyRKDo5S4Sh0"
    b"eIsdUxBm+8cmgLaovGWacBQ5BD3N8DpmOmYpjtnCUea4xO5TLPFanwSrGyXndGq4kyKhkdhFVtad/fR8tk7sTRaR15G5URCZ12gY"
    b"23t7xn7/MWxj664e7b9btI4ce29g5Gp9OBZroQhBkhahOAVg2TVz/FPsb3+KYz7C/ItiVHEssBv80UGp0reA4TLYCg7gnyJA/iJN"
    b"1zP0NJHuSHd3+VHAhyVAocPhcNrLs2kTbyspdz4ByiAUNlY8ChMABqHEAvbw1x0beBo4Ja7xg6CWH4bZKZifgsAhC45fgtlwrxBc"
    b"Ed2fUpVT4FELToPr4fIUVKfg8ppCtdC3NAXBARhX5VtBg320SHO1cm68WuCrT0EDT1ZUpiBUPgjNNV7VY29PQUtxYQo2VaUHpa4U"
    b"3GiN3OmRWjAIW9IAqpL94D0CWgaMHranHyqPQDxrfAuPvTTeyFJAh0vK1eWFczBDAWUSieUZeNZm9zaSYAHdtYpTICp8Zgp2DIDb"
    b"+SDRvGtt+UnYMwDzyk/Anhq3SjS+5xRMlvdjcCuV6TT68NaD4HIucZXTho+m4JMVKfhMqWtr1RH4PF/u2crE3QuKi8EezNDjg4Jx"
    b"eA4qFbhrJd3n40rKafxpwCbrDiLLQ/eIcxkhvq+p8vhyOqTUNXM/XF9Z6lpskXP/Pig4CDWq+yQcGoDpqvsEHKopUAtScDgFqX1Q"
    b"uBfxIEzj9QMD4OP1AzXKdBbrsa3L9rrw4IWHpg8RNRvcF2AcuBU4gIrDTbGYRDZZgQdmn4HJ/ya79HDlbFGIPrIThTa9RPQ90UjS"
    b"e6HiJJzcB89V5NBrZNE7AO1MDAm1hYnZYxH7pCS2VpUPT8mZQTg9ANU8fK78AJTJwWmYVUGEu+4mHTCg7ztkbANQKB8OSW4+QTTs"
    b"HoAVFSdgdxOZ4HdrXKrrJLw4AJWq6wS8uJZs7wenYLaNZ0olPxPcj+V5Hn46RPS/1HjwwiLfy4cykpkPyjkplzehVErmPGgkFwX2"
    b"vAFuksxZqDsD/E8iVKFb8nE/CYVQCuDaWSH5nkaU/XQflNDTz133QBHdf+naz57CFLtmMMVMLNFiySo1wL7lYh4UVZE8tKsK8WDJ"
    b"jLhotP3Kdr9rVJdcUN2SmYW+3wzCb+VMCv7EOFLwtwGYUl6hun3/cjp9b6gKYT9bOQgXSEboHCCvcp1Ap8SP7lOwRt5LsECKeRk/"
    b"eY6gUN3Soivt5wn8fMu9MCONWO7iS/EglljYs5m4aTgTzcOpXil5QrUEZ0hPXFSCs/KxMTV9WgmWDedjzgC+znzMqSmoct640LW1"
    b"vXmJwuTMq/GonlNQpHpS6OcYVYIVFG2w6gRWcGQ7RSwVpvCyFF45AJfYw6sHYHI5GSaJIViqOH0v+17mg5xLvKVeRnrNfrxV9ZR6"
    b"U7iyRmJepRalsIH9Ejv5OVTqPYZNDqgRqkhhS804ddxp8PLKJh4Tapq+0el0MNxWBWrGq+PZQdCvjmcHmaDSL3tFEclHorWea4rV"
    b"4sPYmcJYCfb4Xk5hogR3yOBLEeE1J5NMETiFOwexf8nE0olM7Hv3wwtqQenEUq8zhbfW+FTfEbyN1CcvcMvWe3jvIdWt+mwW4C72"
    b"Sd6Qwg9Zt4/WlKgl0lrmqiVsLZNYPD7filKFDilWJ2XpvUR6+mKCI0YmqfTLjPikomfkboOneM9BKFeLS/CT0uRmy5P2kc0ybAne"
    b"wcBpFeydSP5evteLB9/se5idnCJgEzu5FQHxM/tguYwoOGDbVjXbDE/sGwApj7soeJTgFw6CbbeDeLeEt02JiV/EGGWYsmKThWka"
    b"YyrB+4Y2WdSz/VGgbWb7O2CRcZBsmoG+bDmARKkwSjJGsoJclA+mUXpslBwfCOUVFRy6ZXy4j+PD8SUFziUKyaNgP0xV3aXK4hpP"
    b"ueqprBrEr+1VSDKvZnIfLoXZs+A8577dCqw5C51nYfNZ0N+k7INzUMEARfkaBSvOgYNS0RyCOQ9lCrYqGD7P/5bEYU7OUwycQBAV"
    b"BCHOQZBWlrwBl16gxFCkwEkJ2Ko4FOscGzfhpTRyhjMLQMFIMIALsAKUPPvhEP+HnjW95gJF1VGAXBkgovAMTLjiPKxX8ABN8ZGu"
    b"7E182HTwDMdzwE51vJQDTQH9fnzATsnLZVkG4C9P4eF94KXbI6eplz/Eg8fw6KajeIyGjzqczmP4RAEMZQ8XUM1f7OUKPVO5uSSu"
    b"ksfwyU3F0fJH8WmAo/hMCp+XlRsBU21uZ9oAHVxIk8+Vl+B3juF3HTCIL3IAewxa6dCXmgbx5bVVx5dQGeIudZdSVrm5qtS92LK/"
    b"n0s/bmETlSWcDIWvyMnlqiKruX0U7RSZRMjVLMB0AJZwk12Pezc5nc1ksoSyUvWwjbnJxj5NBP1KErS2qvIw/sb5BP5uEP+wsYrm"
    b"/yzn3U/gXzc5D+PfWza5DuMbLYN4biMVQk0Py7p1AjxDt2I4Je+WrJZBYfEFLo8U8CqOcVITE6xKZAop5xxMIi0veAN8/2aTugoc"
    b"FhxQwUK7HY6JdJ1M9+ngdPgcJfTHo8mOqfQ3RxZeDiiHaY65VEnPc1zq8IP6H1RVHzs="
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
