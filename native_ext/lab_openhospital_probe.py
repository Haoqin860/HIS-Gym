"""Read-only Swing observer for OpenHospital lab calibration.

LabCells is separate from the pinned login / geometry agent. It runs on the
event thread only on request, cannot inject events, never reads the backing
table model, and will not export clipped cells or password fields. Build the
included source with javac --release 17 -g:none LabCells.java. The pinned
portable JRE needs no compiler, network or host JAR.
"""
import base64
import hashlib
from pathlib import Path
import zipfile
import zlib

from pilot.runner import EpisodeError

SOURCE = r"""
import java.awt.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.Base64;
import javax.swing.*;
import javax.swing.border.TitledBorder;
import javax.swing.table.JTableHeader;

public final class LabCells {
    public static void premain(String dir) {
        Path path = Path.of(dir);
        SwingUtilities.invokeLater(() -> new Timer(100, e -> {
            try {
                if (!Files.deleteIfExists(path.resolve("lab.request"))) return;
                StringBuilder out = new StringBuilder();
                for (Window w : Window.getWindows()) {
                    if (!w.isShowing()) continue;
                    boolean browser = w.getClass().getSimpleName().equals("LabBrowser");
                    if (browser || w instanceof JWindow) tips(w,out);
                    if (!browser && !labDetail(w)) continue;
                    if (!browser) send(w,w,new Rectangle(0,0,w.getWidth(),w.getHeight()),
                        "detail",0,0,"","",out);
                    int[] tables = {0};
                    visit(w, w, out, tables);
                }
                Path tmp = path.resolve("lab.pending");
                Files.writeString(tmp, out, StandardCharsets.US_ASCII);
                Files.move(tmp, path.resolve("lab.response"), StandardCopyOption.ATOMIC_MOVE,
                           StandardCopyOption.REPLACE_EXISTING);
            } catch (Exception ignored) { /* Closing or unstable frame, no partial response. */ }
        }).start());
    }

    // Class names for the form differ by lab configuration. A generic dialog
    // qualifies only when it belongs to the showing LabBrowser. Message boxes
    // and password prompts are never accepted as a report.
    static boolean labDetail(Window w) {
        String pkg = w.getClass().getPackageName();
        Window owner = w.getOwner();
        boolean lab = pkg.equals("org.isf.lab.gui") || pkg.equals("org.isf.laboratory.gui")
            || w.getClass().getSimpleName().equals("LabEdit");
        boolean owned = w instanceof JDialog && owner != null && owner.isShowing()
            && owner.getClass().getSimpleName().equals("LabBrowser");
        return (lab || owned) && !notice(w);
    }

    static boolean notice(Component c) {
        if (!c.isShowing()) return false;
        if (c instanceof JOptionPane || c instanceof JPasswordField) return true;
        if (c instanceof Container p)
            for (Component child : p.getComponents()) if (notice(child)) return true;
        return false;
    }

    static String encode(String text) {
        return Base64.getEncoder().encodeToString(text.getBytes(StandardCharsets.UTF_8));
    }

    static void send(Window w, Component c, Rectangle r, String kind, int table, int row,
                     String name, String value, StringBuilder output) {
        if (value == null || name == null) return;
        Point p = c == w ? r.getLocation() : SwingUtilities.convertPoint(c, r.getLocation(), w);
        output.append(w.getClass().getSimpleName()).append('\t').append(kind).append('\t')
            .append(table).append('\t').append(row).append('\t').append(encode(name)).append('\t')
            .append(encode(value)).append('\t').append(p.x).append('\t').append(p.y)
            .append('\t').append(r.width).append('\t').append(r.height).append('\n');
    }

    static boolean fits(JComponent c, String value, Rectangle rect) {
        if (value == null || value.regionMatches(true,0,"<html>",0,6)) return false;
        Insets edges = c.getInsets();
        int icon = c instanceof JLabel l && l.getIcon()!=null
            ? l.getIcon().getIconWidth()+l.getIconTextGap() : 0;
        return c.getFontMetrics(c.getFont()).stringWidth(value) + icon + edges.left + edges.right <= rect.width;
    }

    // Only plain formatting tags. No styles, attributes, comments, invisible
    // elements, alternative text, document inspection or clipped lines.
    static String simpleHtml(String source) {
        if (source==null || !source.matches("(?is)<html>.*</html>")) return null;
        String body = source.substring(6,source.length()-7).replaceAll("\\s+"," ")
            .replaceAll("(?i)<br\\s*/?>","\n")
            .replaceAll("(?i)</?(?:b|i|u|strong|em|body|span|center)>","")
            .replaceAll("(?i)&nbsp;"," ");
        if (body.contains("<") || body.contains(">") || body.contains("&")) return null;
        return body.strip();
    }

    static String visibleText(JComponent c, String text, Rectangle r) {
        if (text==null || r.x!=0 || r.y!=0 || r.width<c.getWidth() || r.height<c.getHeight()) return null;
        if (fits(c,text,r)) return text;
        String plain=simpleHtml(text);
        if (plain==null || c.isPreferredSizeSet()) return null;
        Dimension size=c.getPreferredSize();
        return size.width<=r.width && size.height<=r.height ? plain : null;
    }

    // Inspect only a currently painted tooltip, including heavyweight popups.
    // Re-check its owner, the actual pointer, highlighted row and cell bounds.
    static void tips(Component c, StringBuilder out) {
        if (!c.isShowing()) return;
        if (c instanceof JToolTip tip && tip.getComponent() instanceof JTable t && t.isShowing()) {
            Window w=SwingUtilities.getWindowAncestor(t);
            if (w==null || !w.getClass().getSimpleName().equals("LabBrowser")) return;
            Point mouse=t.getMousePosition();
            if (mouse==null) return;
            int row=t.rowAtPoint(mouse), col=t.columnAtPoint(mouse);
            if (row<0 || col<0 || !t.isRowSelected(row) || t.getSelectedRowCount()!=1) return;
            Rectangle rect=t.getCellRect(row,col,false);
            if (!rect.contains(mouse) || !t.getVisibleRect().contains(rect)) return;
            Rectangle bounds=tip.getVisibleRect();
            if (bounds.isEmpty() || !tip.getGraphicsConfiguration().getBounds().contains(
                    new Rectangle(tip.getLocationOnScreen(),tip.getSize()))) return;
            String text=visibleText(tip,tip.getTipText(),bounds);
            if (text!=null) send(w,t,rect,"tip",0,row,"",text,out);
            return;
        }
        if (c instanceof Container p)
            for (Component child : p.getComponents()) tips(child,out);
    }

    static String label(JComponent c) {
        for (Container p = c.getParent(); p != null && !(p instanceof Window); p = p.getParent()) {
            int controls=0, labels=0;
            String caption="";
            for (Component item : p.getComponents())
                if (item.isShowing() && item instanceof JComponent jc && !jc.getVisibleRect().isEmpty()) {
                    if (jc instanceof JLabel l) {
                        String text=visibleText(l,l.getText(),jc.getVisibleRect());
                        if (text==null) continue;
                        if (l.getLabelFor() == c) return text;
                        if (l.getLabelFor() == null && !text.isBlank()) {
                            labels++;
                            caption=text;
                        }
                    } else if (jc instanceof JTextField || jc instanceof JComboBox) controls++;
                }
            if (c.getParent() == p && controls==1 && labels==1 && singleInput(p,c)) return caption;
            if (p instanceof JComponent panel && panel.getBorder() instanceof TitledBorder b
                && singleInput(panel,c)
                && panel.getVisibleRect().contains(0,0) && panel.getVisibleRect().width==panel.getWidth()
                && fits(panel,b.getTitle(),panel.getVisibleRect()))
                return b.getTitle();
        }
        return "";
    }

    static boolean singleInput(Container panel, JComponent target) {
        for (Component child : panel.getComponents()) {
            if (child==target || !child.isShowing()) continue;
            if (child instanceof JTextField || child instanceof JComboBox) return false;
            if (child instanceof Container p && !singleInput(p,target)) return false;
        }
        return true;
    }

    static void visit(Window w, Component c, StringBuilder out, int[] tables) {
        if (!c.isShowing() || c instanceof JPasswordField || c.getWidth() < 1 || c.getHeight() < 1) return;
        if (c instanceof JComponent widget) {
            Rectangle visible = widget.getVisibleRect();
            if (visible.isEmpty()) return;
            // Only the presence of a visible horizontal scroll bar or a
            // truncated header is reported. Never expose its hidden content.
            if (widget instanceof JScrollBar bar && bar.getOrientation() == JScrollBar.HORIZONTAL)
                send(w,widget,visible,"horizontal",0,0,"","",out);
            if (widget instanceof AbstractButton b && b.isEnabled() && fits(b,b.getText(),visible))
                send(w,b,visible,"action",0,0,"",b.getText(),out);
            if (widget.getBorder() instanceof TitledBorder border && visible.contains(0,0)
                && visible.width==widget.getWidth() && fits(widget,border.getTitle(),visible))
                send(w,widget,visible,"caption",0,0,"",border.getTitle(),out);
            if (widget instanceof JTable t) {
                int id = ++tables[0];
                JTableHeader h = t.getTableHeader();
                if (h == null || !h.isShowing()) return;
                for (int col=0; col<t.getColumnCount(); col++) {
                    Rectangle head = h.getHeaderRect(col);
                    if (!h.getVisibleRect().contains(head)) continue;
                    var column = h.getColumnModel().getColumn(col);
                    var renderer = column.getHeaderRenderer();
                    if (renderer==null) renderer=h.getDefaultRenderer();
                    Component caption=renderer.getTableCellRendererComponent(t, column.getHeaderValue(),
                                                                              false, false, -1, col);
                    if (!(caption instanceof JLabel label) || !fits(label,label.getText(),head)) {
                        send(w,h,head,"clipped",id,0,"","",out);
                        continue;
                    }
                    String title=label.getText();
                    for (int row=Math.max(0,t.rowAtPoint(visible.getLocation())); row<t.getRowCount(); row++) {
                        Rectangle rect = t.getCellRect(row,col,false);
                        if (rect.y >= visible.y + visible.height) break;
                        if (!visible.contains(rect)) continue;
                        if (t.isRowSelected(row)) send(w,t,rect,"selected",id,row,title,"",out);
                        Component shown = t.prepareRenderer(t.getCellRenderer(row,col),row,col);
                        if (shown instanceof JLabel l && fits(l,l.getText(),rect)) {
                            send(w,t,rect,"cell",id,row,title,l.getText(),out);
                        }
                    }
                }
                return;
            }
            if (widget instanceof JTextField f && f.getScrollOffset()==0 && fits(f,f.getText(),visible))
                send(w,c,visible,f.isEditable() && f.isEnabled() ? "field" : "text",0,0,label(f),f.getText(),out);
            if (widget instanceof JLabel l) {
                String text=visibleText(l,l.getText(),visible);
                if (text!=null) send(w,c,visible,"label",0,0,"",text,out);
                if (text!=null && !text.equals(l.getText())) send(w,c,visible,"html",0,0,"","",out);
            }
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

CLASS_SHA = "3e7d7fab77284e10d25cfbfc7958dd04e319e07e59f855a54614120a806d4e0d"
SOURCE_SHA = "e875a0c75f2e59deb41dddecaafa27d648477afa9492e9d9c99083f537f04254"
_CODE = (
    b"eNqlWgl8VNXVP+fO8iaTGxImDPDYBESZzCQEEaMmQCAhwEhCUhJBCAqT5CUZmMzEmQmLxdZaWu2iXWylE2lV2koX24KlQ9BqoQt0"
    b"+9p+XezG17212kVbuyiy9Jz73iSTyQT5vk9/ecu955577ln+55w3fPPCk88AwFIRd4MAmwZ2CQ5wIpRsD+0MVUZC0Z7K5o7tRmcS"
    b"wbkkHA0nlyHYfGUbNHCNImpNxsPRnkJwQ6EGUkIRTEDwqPloOFbZHY4YlS2hZC+CiHUj1Pgac9fWtI8dKmscy6HGQwKXSJgIHhIl"
    b"PhBF8Pvy0ZVl8Vs/EI2GOiJGjRsmgVeDyRKmwFSEaUyyuzKxK8yb8vXmZDgSToaNBEJhOLoztsNoDCWNOMIUXz5+ZRtYcdMkTIcZ"
    b"CK4eI1kfCSVocakve381SJvPgis0mC1hDsxFKM6ZR5hA61tCnTtCPca6UJ+BMGkUF0srbpgHV2lwtYT54MuwCe1KVm4MR7tiu0wx"
    b"mndFWephMUbma1zgp1WxeM+CcKJ7QSTUsaBnIOwGDcolVMACsrRx+0AoQvJ4s89s+kFN2WYXLESYnLU+Fg8lY/E9JptZsEjCtXy+"
    b"IhKjNdzXH1GHccF1CFpjqKOhK5zU4HqSLVv5N60MhyKxHj7bjRKqoQahIJxo7Y3xrPI52ncpgps41MVjuxIGuWwtLNdghYQ6qKdT"
    b"00y9EWG5ndFYMtxpjBiNT18f6+uPRY0oH8ENDXCjBqsyPjpqXoM1tHKUcM39yXAs2hKKGhrclOM2N7WQ7XbF4l2rwkakS4PG0Uyj"
    b"yVA4ysKuhXUSmqHFVMzwbgmWsqw9n5xuWA+tGrRJuBk2ZMJtgBy0si6UMKoWkzaIU0O0M9bFtp6RsXUWyTxrtqYAboFNGmyW0A5b"
    b"EOYMB0xnbyieMJLkXKFoVyjeVW++k1iOm9tWbb2BTts4htgiqmGvuU3CVthmel3dniRHzizf+EvK2uvc0AGdGnRJMIDAYOp4QlNA"
    b"GOqpLWa6Prmdr70ub0j0QliD7RJ2QCRb/+vJZYkuQr5QSPI1xjpDbEkiyQ6MllhYqXsSRCXEoB9BdsaiO414Us0g3JTXj3IZ5PW1"
    b"sbvEIaFBUsIA7LT8LPssdQPhiDq7M9Tfb0S7ECp84yLj2HWK/25mvoc9ov7ShG9kwr1MGLwUYS28ScKb4S6GBmUQhKsvSyhyu7vh"
    b"rRrsk/A2eDvZc7QyEHA3/QWZ6l4J72AS3FNAxnyXhHfzm2NXuCvZyyP3S3gPjzh7jXBPb9IF7+OU1JvsiyxjL3xAwgfggxRbcaOH"
    b"DNwUSnb2sivqvs3BsWIFg4wB++FDGqQkDMJD5FmjYnrYgARD5DfBqBkSo+DUHKzR4MOWxw2vJiQyIm44AA9LeAQeJdxjHp3sdxlE"
    b"z9DyaE0hfBQ+psHHJTwGh6xAzyYgf7QYbGR1KDgMMv9PSvgUr5hgTbcZu5OrQ/18tMclfAY+a269KsYHmZgtPA/VMN1hCUfgCZMF"
    b"DzYZpKJOOut8Xw51zmqLkJgchS9okJZwDIbogPmIKPoSSvOW/N583kNu8CQ8pcEXJTzNli7O0TSCPWJ0J5nqSxJOKPeIm77wZVZs"
    b"bThRZjrEAv+SymHP+KqEr8EpUkRfxify7r6Zab8u4RusT2fEiPYke3noWxK+Df9FbpAY6EgMo1AwT7xQYv0umWZLIuCC/yZHns3L"
    b"fyDhh/AjQuq40R8JdRorIoRPN+QR4LLCyQU/Jhenk5Yt6YhvSfgra5e54Ke0l9sFP0coVzOVtb7a6o694b0De0ngWLRnr9G3tyPW"
    b"tWdvoj8U3dtJXm3Ey2jh/yCAC35JwvG6q6MdiX7a4dfEbgmL/lsJv4PfE7B3mkmMNDc9W3BG9FYqFQgSDFUWPEcrie3zdLuaGfxJ"
    b"wp+5EHCw3vo5iN/Kl3vZ7V6S8DfWNGcN5RQ8+LKEf/Agh9waFeaMPf+S8G94hazfHWYnWOFrzB+qNeMpdVQiUJauhbMSXmNAcydU"
    b"hbKGvIUlOC/hAtcennCiJW50G/G40dUavsNoNUiU/RSHiCgoQrlQy55nn8iKj5XhPiOaIByqKUA7vEtDR3ZSGp7lyfs1dFlRM3yk"
    b"tlgs0hbud6OGbomFKE0AyAKlaTkwkqUFDSfk4lEb16puLIIbKcfhRIkeLCU8UKrnknAFWTBBJdzooM+bxKwakpihV+JkzrasjKbY"
    b"QMJoiSXCnF15cqpEHaex3xP7TBot9eVmQ4IxIp4hcSYTF3XGIgN9UYueZ66QOBvn0Ew4sT62q9WIkBkNyol2HyM4EVwpcR67TCkX"
    b"m9Y0UdbHBkwGV0ucjz4z+3N1uF71MjoF8OayfN5BlQT6yfExkFdctWeFxAVYaULmhnAiTMo12Y7ygdE8r2Gei0ZXpKN8kmxdwYTX"
    b"SaxiD9TCiYa+/uQenrhB4o1YTZUSbbg6HurvJUilyrI73DMQt+qZudlb56Uhmy3BpRouk1jL0s+6NLkZhXWkx64Ey7BCYh1buzSr"
    b"jGqOtnbGDSPK8yslNnBoaKrqv8Pgs6ymbhLXjPaq3FJpJFSolyI+N0lcy6DBpS3FAGc0ildskrgOm8mOO02F8zjC+v8vFuSBWHwD"
    b"gXiSoo92bZXYhjeTuyVUJXafb0wgXLouHNkpXw1yOUlg3KqMO89a3CjxFtxEApLAhI0LL1GnjsNjP7ZL3IK3mvZuCcUVvozy5OEm"
    b"hgsG9tIDuE1iiK3E1jZNdAA7JXZhptDmCmgVI0oOp5HeRsMeib2Wq9eRdDs03J5bhzFvs69C8j1vrrE7YnWx3ayHqMQY9nOZEWZ1"
    b"B6P9A3SKSl++Q4znMqokxLjEBCYz3h9XpfjMHLTtUOOV5jQBLtXxV+SZbwsnI0aXScXhsJsxgMpyh0/VnziAb5S4l9XoUs5O1NQm"
    b"Yjt3py/x5WUN35KrEYq4WCRSF4q78S58q8R9mfqvOR6mU6i4dCHVRu7eWDx8B586ouG9OU3rCq5lQp3JuoFkkgH7HnynxHdZXXeD"
    b"+rbRxaPbXHg/tyKdJtv3krE6Q/0ZkH+/xAfwA+b2KsesMUJKYXNzFJbkSSsPmTSERg9SC477LSAan5I3SkkczJyzXuUIC+AfxAMS"
    b"P4wfMZtqc4GJxVOGW5ocMKY1FXx5VOJB/Gg2zybqbCLc2uQTXkmURVdTiB/HxzQ8JPET+Ek68usvMZ3KHGAdBV9nH5L10/i4hp+R"
    b"+Fn8HLnhJanNhJ5RQZSuhkro42+i0qFJqNRyROITvI+H+Kw0ukMDkWRmniU5KvELmDYVZm6zIRQZGPOVyvpOVIhDeFzDJyU+hV9E"
    b"uPIyhKATZhwpezir7Fmeg/eKtmbs5ps3B4N5YceFz7ALR8LUW5ODn8CTGn5Z4lfwq5nmVLFpUp8qbX2h3Va0qjLllMTT7IUMcJka"
    b"w4XfoPBNWJUHU31L4reRGobi4Yojc7qy4bbh9a1RhN+V+D2kPqK4n1oHguURPkt9l8VkXBX8gPJFJ1G6MYw/kvgsn4mlNaGlubub"
    b"ui2e28aXn0r8GeOCm3ChK5w0K8kwvtOF1D44uhmbXfhLzkBWpv61xN/gb2kuwjmAm5JxATdf9v2NC/9A3Lh9c+MOrlhr8XlJWn5h"
    b"+EvImAxQM85B/8xtmzINAxYx+qvEF/Elko2rCPKn+v9NQs+TQNuDXLTswJ/y5WWJ/8B/Wu4xbKzZOQHYGE6McgtKH/+m0B39/YBo"
    b"3PgvsDHbsxJf47Arzqpwg0mjrxDP4wUNL0oBAhFmXGoTmuaknDOaFVjLcjTLpHniKrh5c15Va8KWc4Y2KuviHkDhkMIpNBLfzCEt"
    b"Rrw7Fu/jGv66S322Z/7GTuJduUKtY4EMVYIIIQqorhRuAhVf8HWoyTxEL6Uo4l81qBENxZMuUUxG4u/ece5eE8lCcIuJUngENUVa"
    b"3EjEIjsJ1Xy+y/xBwi28YrImpkgxVejWZ+0RklV04U/7hP9G0gh2N+wm2RIjjUDO6TfzZzmbG+aJGVLMFLPMQtj0zYSC2vYxLquJ"
    b"2blf080ZcnkxV4orxTwKBDrwSoNKoAhzGcODN57HVcc8eJlqFeFjFZeRPgizCEg2uAQ1RM4uxcAlKiwF8gdK2q8AbhGVUizkL8uu"
    b"m1u3rmitDwY1sSjzbXf4jM20wPyWzkpbLMV1oopY7YqHk0bmE++uvIoZ77vD+B+a2xvH2zu/GV3iBmqzTbdIkF8nDE1UjzlBfax/"
    b"j8mlQCwRSzWxTIpasZzifDTd8Of0YXo654q25qZg/dam5g0NlP8bX29FDW9RJ0U98y9Z39DSuKK+YWvDLcHWtuC61azBBilWidUE"
    b"l30xdtlNl1Dd6LFc5WRtmlc5mghmPFvZoGF3p2Gdyl6vPghrlKb6qMAe5/PaBqrQ6ISdO5pC/SpVaYK6OW97fjShFky0044lkVBf"
    b"R1donsV73jXjxs2GscQLEa69hEJyMaNhp8pJGzSx0SqW85Nogvotz9goJAHqYrEk19X9TUayN9aVKAFnsVPcymF4mxTrRWuJ2Eat"
    b"gu/SAtCSDl7SKUWbuJneDLfoFj2a6JUiLLZbpaapXvMnyspGdXLaNdRNMBuLU5NR2Jf99u1sm1iLTCHXkNcRQs1rjMV2DPRfugMd"
    b"tbBtT7/xf5s0t7z02rKxs/WhSKSVgII0LYNRQnf1qymDq2b9YKQJcr+rLuugmujPfAIZl5QAzySGa6AWBPB/JYD8CzkltpvobSK9"
    b"Id0d/mOARxRBgVgrGq3pK2gRLyv1254GbQgKGgNPQjHAEJSaxC7GZov4YSJ10D3uT4OehpmNdL+yKeApS0NgEKYHPJXqwWNOX+NZ"
    b"TK8p0OyHwG5b5j8JVSmYU34KZpan4YYUTC63yJZkkVXZZw6Cy2tPwQT/ECwbtIYfp11RNNF1OrjOwwINNA3m2ZbjObgK+epGNyGQ"
    b"i39ntYS9m4R10n0dSbNyEBy2x0mC1YPgplswBQ47v69NQaX/BKxtDKShqan8mWUkgNc+8yDo5V77omqH7iAhFPE+Ox66+FyWIHPB"
    b"WVCEF2EyODRo0GCtJtZRkQPei6QjpCFWHv8kZckzDWzKEBOG4A3+J2BjGm5NQ+iwqWT+hmPRHSc6N90/omunwKU7T4P9SMD/GLhJ"
    b"XT2HQAb4Trrpqy7QXZam03B7SUEadlVkHrz2NNxhPjkyT7pzCO7MEOha9kvBUXjLMBm93JN5KT8K78x6vo+f3fS88ciwHgrA7obC"
    b"NRop3MVfwa1j3E/KZ/VvD5yCiQG7zfNeW4kzDe9PKUuk4cF1pP4DKZhH6j/Aik7DR07BZHU/DgcR+OkT20yf8NOCT6fhc2Slz3vt"
    b"2yqOwnG+PLON5fvoGB/xgNNDPlGuwZMZDyHZXhs2xW6wK6dv958C6fecTMNXyEHwsL/ESRudLtG60vBNz3c830vD9z3Pen7Ct595"
    b"zvDtF2qwMeD5VRp+MwjegOcP6kEGPH+khxSzISlfODwsTCHYi0iIleSyJAV/IrSkeIAMzdG0gzQ0nw7yl0GYTbe/DpLz0bFIkhcf"
    b"hQmsdXr8+0ElYKB8CP5JmwQOB4bg1XUVp8id03BObUsPF6vtuv0o2ky1lPKzkxmQiipIRTgi1WQqm9B9DopZrHMwR0P7cnokAW/B"
    b"TaaA+CGybSHd55sRZD/iP4laCp73n0CtqTyNBbzbSSxKwbO6/QQWratIY3EKvlExhCU8dYolyIpxZkEkk9ja7NUVZGKcUuVU9+lV"
    b"mtf5EOhe7SGYVOF1pnFWCgqJfK79Yab1Or2aLY1XVbt0F9OXpaCYZst1VxoXMmcS6FoKiYI0Lh6EK+jt+jTWPAW9m+hxOf3VH8NV"
    b"GVJ6DeoFQ9hY7dbd7HX2Ct1Vii02r9NzRncHhnD9ERMdKhgd6LDQtK7imSryRYfX4bUfBG+F17Go2qk7iXbDPgdhwwsjIbEVJrgu"
    b"wAoNNQ2LCKfgHP+bo7vPg58A4hzM1qCXbmXm7UpS+0VaJBSKxAEuwhRwmi8jqHIRpo5QkJWof7Ws9DlyI0n3Vf40bm4MnMKlgZMw"
    b"bxCrbEttyzxnqu0MbazyZ6qcNlIyqfkgPKA7vNoi1iWZNgVv0l0nYX8KduquE7Df1OJtSpFdeoEKU1IXxympS3encasiYP0V6oWn"
    b"wXkIlvBwB8GUUy88rJ5Pg0cvTGM3Ie4+G+qF1RSkk4kbhgehkO87UuDcJ3CfRsqLsPCBx2DqDPsjUDqTLhMC/iHsIxLdfjighLs1"
    b"wLIxUuDt1ZquncSBFKzRtRM4QIZwmOQ38PRtNvKUXSkIqBeKBcaSFx+B6bpDJ8e6Qw2rQCpQ7xSxeGfjoQtf85wZiZCNIM8xtK+9"
    b"CLPBpcF+ekTkxJOxCFHkDisL0dABjiUoPAuTz4IofhXEK+CY8QpsO6tCLIb9Fga8nXCICGGLPyf/NGbyT+DjUM3iUwCSmit1h6VA"
    b"h1IgYSk9saN6dQd5quWRfSrfqZR11D6Ci1PBeYE8kQU9BzNI1mI8CzqJRjK9iC+ZMtmfpbCfBGD7ZED5xjTSfnAQSklHb7I/CoV0"
    b"fzMFACUltoqtSVmFop1UahpncYomGRjuInRnYLiLpUrj3QSXft2uO0rxbTab54znTDnFGRPek4IqJrzHJHxHCubr6undnH/JTFP9"
    b"9E7r7uN1asJcmu0JDcOeYFl/se5g09uV6efTxqbpMwyVIO/JMLwjI0tRCu9UaFbtrLBtWWDf1t5cpTHF+zhaTpHmCXA+yChiqyrw"
    b"Kv/50EFCE5eXQuIhChCafpgDYCEbDP38/oi34Dh+TABHSxo/VS11eRoU5WF+prPR8OdtNsF0xzSoLtKLVNTpehFH3QSd/ueoc5Pw"
    b"lB6Iqe4uxacJETNqPAQnFEl1sY1VRSUCQesQfqmqxFvCMn7tIDysO70l3gIFohP1iZRpWEHqct+2R9m77qT4mGhJDtuZXKHwFNb+"
    b"xFL8OmFHiV5s2c1pskvjN83bd6o9ukdJvVD3sNSlOv3PUk9UKp9mcfm+yUVNMaN9JeSlt+4rwEMXPq/cJpyCdWyBsOkNPxyEWtMb"
    b"fmwZb6E/YAbyT1Iwke8/p0AuxTOHwFmKv7CRAobwV2qBZVQW6g3EkoRymqy2EitCL41rrEnMrhR/p1xBU0todI6urL5V5S2L5Pej"
    b"3Zbir5kF3WEK+lwKlvPWf1QuaSpC4z05Y7nMPU1FKGZ/ygjqshTBAUWBvDjAccwBNRa2p1qwTQ5QTln2Lwo7nxtOPDgdZs2C8xza"
    b"hEG9vurXoOUClUFYhBo+SLlGUNzPpZnzlIPw0xoOnYNFBAPn+B+cHjgPk81iIEAUcuZZWMOVrJvyl5WMRIvJ1+JHGHgWHK8wEtaq"
    b"cnwMWZj/va453HuRkS4/kX2YiPY/C8XnWShG0Fdh7nlYr+EOmuUUac9ez/tOZ2DOZjmSLqfnUgN/B3/Bwt1l3B/R3Ud552/cE6Tx"
    b"76fNIgr//hT+a9MxfIUeXxU223E854SRtECV4wQscXOrPNxC2RWv0qeE2FTS5X9S2AGOCVdaFKoWioipSbay9WoC1wIafN5fKiYc"
    b"FyUChsQkRpOnIL7pmJjWNCSmj6407s1UGtQ0qcC8nR+Hiyp2Dc4HzpPiCpXPyJU28NAE8i4xR62o5XcFqVwPsd+lxVV8ufqYmF8q"
    b"/CNubf+im+abyWWJmGor9jEubnaRuOVK3HUV5U+IBbanxTVD4tqNFTR+vRp3PC1u3GR7QtS0brI/IVa0DomVG6nkbDqiKu1ieE6s"
    b"oc70d+puanIJFJZc5FpdIycTG5SdbmHjnYMpZLpzMB0dxb5XwUMJ6iJcz+UP01FvRSxAiM2qjBWiC2yiXWyhP37aKkL0t0N1AQI6"
    b"YL2IUMPbJ2LidtD/A5eij6E="
)


def install(session: Path):
    bytecode = zlib.decompress(base64.b64decode(_CODE, validate=True))
    if (hashlib.sha256(SOURCE.encode()).hexdigest() != SOURCE_SHA
            or hashlib.sha256(bytecode).hexdigest() != CLASS_SHA
            or bytecode[:8] != b"\xca\xfe\xba\xbe\x00\x00\x00="):
        raise EpisodeError("lab_observer_pin")
    output = session / "lab-cells.jar"
    with zipfile.ZipFile(output, "x") as archive:
        for name, payload in (("META-INF/MANIFEST.MF", b"Manifest-Version: 1.0\r\nPremain-Class: LabCells\r\n\r\n"),
                              ("LabCells.class", bytecode)):
            archive.writestr(zipfile.ZipInfo(name), payload)
    output.chmod(0o600)
    return output
