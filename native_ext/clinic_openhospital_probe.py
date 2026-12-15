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
            if (widget instanceof JButton button && w.getClass().getSimpleName().equalsIgnoreCase("OpdBrowser")
                && button.isEnabled() && button.isFocusOwner() && button.isFocusPainted()
                && button.getText()!=null && button.getText().matches("(?i)(View|Edit)")
                && button.getPreferredSize().width <= visible.width && button.getPreferredSize().height <= visible.height)
                send(w,c,visible,"focused",0,0,button.getText(),"",out);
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

CLASS_SHA = "1fb04d3de65232a7f1a1b307b89f34e17fac5047537d670effd580ee26e052dd"
SOURCE_SHA = "137ee80cc9ec9f65c28fe3056679a7fa2db83ff6547cd51e095e92f13aac2f42"
_CODE = (
    b"eNrNOnt8U2fZz3OS9KTpoZSEAuHajVuatpTBxrYUKG0pI9hSRktZyTpIk1N6RppTk1NKZ6ZTcTrn1Om8tF7HVBSnMMTQbW6CF+b9"
    b"Mp2XTZ3Ou06dOpUNNr7nec9JmqYp4/t+3x/Cr+ec932f93mf++WcfOPlhx4FgHXSPhdIYJPBroADihDKbg7vD9fGwvG9tW09N6sR"
    b"A6ForRbXjPUINl9lpwzOCUDtRkKL7y0BF5TIoCgwDUoR3GI9rum1vVpMrd0WNvoQJL0Xoc7Xkr+3LjR5qrJlMoY6NxFcpsAMcBMp"
    b"icE4gt9XCK4yB9/2wXg83BNT61wwE8plmKXAbJiDMJdBDtQmhzQ+lK87DC2mGZqaRCjR4vv1fWpL2FATCLN9hfBVdrpgLsyTYb4C"
    b"C2BhRiaDhKW2MZxU11yJ4NqrGs3xiB5lNPN9Fl05IEus1bpiqIDLZLhcgcWwBOGyLFeRvnAiqRokl3A8Gk5Em8wxEenY0bFp9zXE"
    b"ScskYAuIeJZhmQLLwYfgJFoahw1mb6Fv6i2VoUYX+KFKhmoFamAFwpypiEYoVcVTh25qDWGWL9RYOVmbTMdKBa6AVUR2kuYGEGb6"
    b"CgDKQFJztg1Em9RYLOmENQh3+eq1Sl99oEdLGH2hihU13f4o6SXFl4oqvbeiSqykoqEV3fU6X3r4kurRE3Faj6fEcjQ8zEgq/CFf"
    b"d32Fnx6j0dr+/tph+peKRmv6+2vEI194EI1Whiq76ysJNuTnHaHAOr4xJ9cocC0EEOT+sBHpY4GWFzDqyl3sWGsVWAfrTek3xcJJ"
    b"AvZMYFxMkoA2QIMMjQo0sYym560jTKP97Vr/QEzdGu5XndBMsm6I9muGoUbJ5jU1bjQm9KGkmmAKr1NgMwTJcdVXD4Zj+QSabk0E"
    b"OuFVCPYIidoJrXSGhSgYJzSGC1ZDmwLbmFNnRoZO2I7QRNILray5tvs1V1SvujVUW9NdaHTlranMQ435sGr8odIJHeQejYy2YiNp"
    b"0gmdZBqxcI9KtNxAS1G9JxIeMDQ97oRdCOCEG9mFyBbCe1XWpBavGFbJZk0VBbrrnXAT7aPV7L49xBObSYRcR4uKU3osJD6229SA"
    b"yXAFDypDgYpuvxOiCD9niBt7/muMzvf/IHAi5DIxqHRBL+yVoU8BDW6m6Dbu3gl1r3qAQyiFPQquckTvH6CgilDjmzJCT95YxwfE"
    b"FOiHeNZHKFaszsXB0aadjJPih1oAU6u5iTANwKtlSCiQBKMAqa0Z5PZeLR4V+YmMej+NDfWAwbsPKDAMt5Bp7U3ogwPsCMGC8SkF"
    b"t8rwWgVeB7dlsld4yKjdTo5CcCyDEvLAFj0SZtMikIwTM9Q2XYsbIsG8QYE3wkEEJaLH95MTiRWELb5x4CYSqh4nq6vLR1AIpsAp"
    b"t8ObZXiLAnfAWzMiyeGlcVCLidhcFB4YUFkoF1He5H0C/9sY+V3sKU0XB3wHA76TAYMXA1wN71Lg3XAPBySRMBCWXRJRlBbfC++T"
    b"4f0KjMAo5ZuJwkDAA/QXZKgPKvAhBsHhYlLmRxT4KI8cQ1rU6OOZQwrcxzNFfaq2t89wwse5rukz+mPrOWIeVuCTHOlcSSOcMJI7"
    b"NaPPBUfg0zLcr8Bn4LMUbnMLhi1ZDSEUk2FwyDRyYzvTaE5STjtmmVR2dwvHORccheMKfA5OkJswjggbViYtZmB5tq4E0nBShjEF"
    b"HoSHrEojF4AMzkKwk/kVjhBk/F9Q4BHeUWotd5BbXBceYNa+qMApOG0evUlnRmbkEs9TdQz3ZQW+Al81UfBkq0qqiRCvy3150Hm7"
    b"LUBC8hh8TYavK/AN+CYxWAiI3CspNG7RXzChkp6/Dd+R4bsKfI9VOT1P0uT2MbXXYKjHFfiB0H+Cle2CJ+BHMvxYgZ/AT3Pdu4ko"
    b"CGtxdhdOsFmlJrnoqwwVckgXPAU/k+HnCvyCQ5J7MghZhJZs79NZOzL8Mt9yWAWbNDUWdcHT8IwCv4bfmMLt1JIaFZbbRck9K1cX"
    b"2SgkAtXvFPg9Hy1ryeb+AWOY/euPCvwJ/kzm28uYm/RBJmP2hKhjcVrHhnEE/qLAX+FvpvFuCycE2RPOHN8gw99zZb2TIq0+xMb1"
    b"DF+eV+BfXLKwGXWIoLsa/qPAWXhBRGUWZYOvpbDv1E1WciGmuZI6CucUOA8vWXGY/WeTnphEcwaxEy4gDItELzJxxXj2puRt5W69"
    b"JzWpCkj1JvT+lKGn9IFohRZN7SelWCs8Ix6GqAwXl4o41WKpcMTQ9qspChzGYNKsIkjCiApKaDMl3KgnRExekOfcPWK+1lyuk9GB"
    b"sKjAeodmxNSoCeVCO8oKOlnmXFSKNdboM2zlf5Hp2Im9zZZtVEAO0V7L6J7CUgWnc1Dg7cLfeHKGgm6eZHI3myESZ5IjUunSREwH"
    b"KnyieqjiCmWJE2eRdnme1I1zFPTiXJpIinxzV47ZmcZSd/HsN67pyfYQDE5lIxedyeQealdxvtXCZAWyPRzV9MZBw9DjMlLjVj7R"
    b"OvvUyL5G/YCMFXmSbOihGEXaNre6cBE8TxdcrOASXEpRmV0pofaqiYQabdduUfOsc6PWr8aTVD3UFeNy+IiMvtzwkV3lxUMyVlEy"
    b"mUCXeaoTa8jLqUEar/axVsGVnLvKzGo/uDeuJ9QmatVc6MdVCq4GMyY1i8Y1yrNXKbiGZxUtuUmPDCbbhuJsWn68RsFreaHUWthG"
    b"McAQe+B5J66lQCCcqlNTh1LNUc2o5E2LnVhPEaCXNzDsAlxFF97QhKCKDaaTVOjx2HCKLxUZr6E4WZG7qMUjscGoSuW9BZGZiGpJ"
    b"Qb6oqIVbJlMVCTVClk09AB9KZGyipN6rxQxmZgFuVjDIzLgoHqsxsjIm7lXYImOrgluxjVLeuOE06npMDVMqdRrZdrbct6tAUeLE"
    b"67mqYrY4JlTW+7KkWg+qKelUlmbq77BdwY5MpBRNHFLLU6Yn9q7Qkr0rCNOKvYPaCifewC9JMg1I27aNKU4MRoqbbgrraqKyguaD"
    b"G1PsfpXcIyzuphbB8s4be5xI7VIR7asIbpTxxvzSo4MJcmEIb1JwN+4xU4+Y3KyGRZC6PC9IGbxobTRh6lzYQ0kQIwgLLw4po2rV"
    b"qFkC2iMJPRbbFo5T7JiJexXsQ42IJCoaqBlIGnqirddqeie8KzIb5VeokcezlgujuE/BGPZTycHZlapxLRKOmcc3honRuXmMbsmu"
    b"0W6dGRzIT95ZCALAVU4kIouSYo5FOqjg/ky11aTHBvvjIhOTtPCAgsN4i1lmmKIx8/zsbOWcl+hJwhTRU3irgq/F15FVRkzWkhPz"
    b"+oQsSee8XsE34BtzSWglM4lxwV1Iq0JVOXB1JfgmvF3GNyv4FryDbOGVt5gpw5xg4wm+wjnE2p34NhnvUvDt+A7KiReFJhfNkVic"
    b"rmyiyy/CjBqLZQBZini3gu/ic9jCNqq94cGYkVlnSu5R8D34XlNg5jGd4digmv9+ynpnUoLvxxEZRxX8AH4QYfElEEEcZjwsdzqn"
    b"XNyQVx8J2LrJh+/aFQwWrHaK8cNI+eSjCt6Lhya8iOSGlZtX+/a2tg6SQUv+Er+aw48p+HH8BJVWht6iDxFtlDvGW7Rc6ILR8JPk"
    b"BKGbwjW3dDOyIwp+Gu+noJtQB2LhiNoQIxO5xncpabwg9s8izvH5rBqNazUuxMy6LKUPGpkFNRse631Ut4lCLa6n4oP9PWoiJQq1"
    b"bA1oUK6tzJR94+WcCaQOUAPYzwvjj2IlEtPiWiSVHFAjWjhmDKd8WUIuIQVk6sPMmyGLFL13vBjlcTgeZepSvVoiaR6bpBQXN2lL"
    b"DibEvXcwFuOHSg46xxR8AI+zvPWhhswLB48v/70Blf14Aj8vY1rBkziW6aWFrFvF63lbf5i6aYePjCzIiB9S8GGOZlxwb9eHrFAW"
    b"wkcUfBS/aM6bFs2BzEv7dhUMZdx9f5A3fknBL+NXqITIbsx4SKUvGLxUjw7hGQUfw68RnoEEa0gdx7POd0lIpnAjJ37DSr0+Tp9m"
    b"3uX03mCqNJjRrVVIpTZmdNtu6taJ36L03hPTI/tUbu/wOwp+l0XIHJupo623l1pVbv2eZ4DHFfyBVaFwNSVyM01TZvkRqaLXrNhX"
    b"408U6ETqXKun7KQKvUvHpybVtnp/j061rQufhJ8x4l8o+DRSi+pMWvVR9nXRpD11U8jsGUoA5m4qXhnnbxT8Lf6OyBeuwa+L/xf9"
    b"QIEaPhSs7CSC8XG+/FHBP+GfLaPM6r0iLx+0aMkJFkay+ItV7I2/gyEYFz4LNkb7nIJ/5ywgFGWJImio/SX4T3xexn8p+G/8D8L8"
    b"ix1Cy9ya5s3mxPn1eZJl0AJhPrhrV0FRy/hCHg8dFCkSbkA8p+B5pN54elhoYZua6NUT/azNqy72gYzxq/sJd22D2McEqWbxdBYv"
    b"KOCQgHKcL/gK0Kyes5KkSDb+fugQb9CcEvWyJVzUJvg1b9IoAZckK5JTKiYXSahJPbafcozPd4mf/lxSiaTI0jRFKpWmW63ROMgm"
    b"ulBhVErliGqowd7mA0RbTqWUx/0ufndpc8FzkluRPNJM80OdaZtJkflDk0yWoNllnpNmK9IcdlmnljTjAk1iKV9mUL0mzWexLSAe"
    b"KaRRnOl0SotoQIIYUNWEU7rMkgq/miVmi6FCWqxIS/ibn3NH++6G9qZgUJaWZb66ZQlvow1t4rMGS8KnSJWSn1ANJTRDzXQrQwW5"
    b"neqt+9SfAEMtU51dWDdOqZo6SVPXSTLWpCpLKyZx0KQPDJtYiqWV0hWytEqRVktXkvNOhMt+6MzCE58NHW2twabdrW2dzVRjtrzS"
    b"jjo+Yo0iXc34y7Y3b2tpaGre3XxDsL0juPU6luC1ihSQ6qgw6tfZDrsuIrqJc/nCyTm0oHBkaV3GXIUOmg9EVIsr28aGrmxNlusB"
    b"1CZQI0N+FDesYtTRGNzesdkpUT99x3/NZymya8rA/dSUTPHClvrbaaScyL7W8IDIwrK0mV8pFYxu0hYEKRQkfcXC/T3R8BIL95Ir"
    b"pvTjzsnAK8c/NBXSZX4Ma94vkmenLG2zXvYUBpGl7aSpyVGBCGjUdYPfCw20qkafHk2WQdH0IqmTMqG0U5FeJbWUSaTlRb6LE0Bb"
    b"QrzlRkVqlbbS6CaXtFvaI0thReqRIlYnZorX/HFCbYvgnE4N91LY1xPD5Cf9uaNv5erE2mQSuZkchiLmkhZd3zc4cPEXahM2dgwP"
    b"qP+3RfPIi++tnLzaFI7F2inGkaSVYJyyjXgNwMFetn6FIEsU+pZeEqOypFlvLKYGpV7GBIYrYDVIAPQ3R1ov1QNKG8Toeho3jI+l"
    b"RlAoTTqgiBLxLJqZQSOku8N/EvAB4H/F0kap2VpeRCgYrcdvewTkMShuqXoIpgOMgccEdvKnMgt4LtgErtIx8PqPw6I0LE1D5TEL"
    b"bhsELLgakATcLP8ZQpyGWvdVabh6BGT7YbDb7qcVlDYxTSDN3ECphl/YmlvxnXRECd17vfIZcHqLHgP7A4ShLg31gWJvsXtjGjaN"
    b"wLQa9xZ6GKVFmmsRc8e8RWOwdQRme2U+8XpxosvdHig6DPfUuHcIIK9XFkAz3Du3ursCRfQnH4bBzPJCc29I7J3h7s6BuT4X7TT3"
    b"brF0GALeIneY5kZhpTsyBipD7Qu4MghLvK406Eyne3Ar0+J12dMwFJCrqtPwGv8YvD7g8jotBtPwprLiNNxZk3koJ9i3m0+OzBNz"
    b"eXcGgLkZH7hOwHuyYDT4QGZQfQI+nPN8Lz8TXXfufCCrijngcsF5mC+DvHTh4lnnYZkMA/AilJJiz8ILlmLvIMUW0V2tOgNKlftj"
    b"afjECDhs9xMDn9rqPw1HR2CJ/xQcDTi8RPADZ2CWuD8In6eWjJ4e3sMGsMbupw2PpuFLVWk4U27fU3MCvsWX7+9hSu+bZCduKJqG"
    b"56Fahm9voPtSZKPhT0wWWfcQWU66R2xrCfEPW6sfXU+HlNsXHILrq8vtq0xynhwFoTDHaXh6BOZ5HafgaVJIURp+lYbfjkLxQcTD"
    b"MJfXnxgBN68/EZDnsYz/sGftQTsevnB03jhRi8BxAaaBQ4YnUJauQzL48zBLhqcWvQizzpJt849IfmqZtZvMWqZNTxF9z7aQ9B6v"
    b"Og3PjcI3q/Lo1XPoHYEQE0NCbWdijprE/kMQ2+AVg3+KmTH49wjU8uOL/o9DhXh4DBZWEeH2j5IOGND9srDcYjE4Jri5m2g4MgL1"
    b"VafgSGt1GiFg99pPo30Eqr32U2jfWpPGojOwyMIzu5rHBFcsznPy6FhVGl0thy+sdHcdy0pmKcjnhVxehnIhmZdAJbnIcPQFcJBk"
    b"zkHji8A/3KPGzJSPXA/FUE4B4Y9Vgu+5VaexZBQ8hH2a/V4ooXuZ/RB5kaDYcRdTzMQSLaasfjvCocDOPMheWfDQ7ZWJByEz5mKr"
    b"5WRWtKj32sWC1yGYWelBD3svT7EDy+zH+gjM8Vd5He5Bm82D5V6ZXbd6DGdPRNXNQps3Sr5O9wUj0Mr3RSPQzEJcZBJw2RlYw/fL"
    b"T+Ayr0MY+TJrXMnje++jYMlH7bDZ3F1iBx/EmPwjkGJM/kCRda4HSQkrRkxyr2AC6H7lCOzg+9VMAN0DZ4gAvnuwTmj+ah6tGz9/"
    b"uTXOnD+bz/fgeptNbHN3ZQgglgaZgAUmKxtGoJfvDWfgpjyCtop5CpMebBRnruOJjeNn1ljjzJkLzDObzTMb+HLdGG7JObkr52Q6"
    b"cYu4e3CbQL82D311Hvr5Ge0VwJ5rKjdNNJW2ibaxQXCJ2z24Q8Q7spWdr2ArXeO2wnyERiRgPkKBohrbjSvse0Jta2Te3x1wep1n"
    b"yHKcaQxzlvBglAI89p7CKKe7M8RScRpvTmN8BC6zHl89QrZC7k+CS5TLZC6mqmxrXOUuRmocwru9znJXGocCAvNrvCVpTHH0wwSP"
    b"byt3PYgHJQgoXiWNbw1M8057DFy88k5+JtQ0/W6bTWK498kQKPWWchjCK72lHIame+k/x54Sko9AO0+MA2XeMpFdZcp09HwcP5TG"
    b"+zx42N2Vxk958DMiT1IMftbG5FMCTOPRMfzcmhnlM5jwBw/B496i8hnlLlsavxBwe90n8BSpUlzg3j338t5jXofXbbEDH+IoyBvS"
    b"eNq8fTXg8XqE5Sz2ethyZrKo3O4t5TIdUuadmWMDHhFbVxEcMTXTS/+ZKbdQ+vz8bfBP3nMY/N4yD35dmN8icdIoeQ7DevCbDJxR"
    b"x8EZFGH9B114+OV9FJlEzqHIkMk5+O1RWC9iOH7PsrNath+e+D7VHnz/IYVrDz5xGCwbHsMfC3jLrJj4WsYoEoOZDUxM3kwoyewx"
    b"iWdTpODaxqb4pEnFz8i8GejnwhcY40ryBcJIdkkGkcU413TUX2VQOi2UHJApWV5ZxbmSAzL8kAPyo2uKbGtkEkfRIZjjdZTLqwJO"
    b"v9dZXTOGvz4ok2B+n608cCMsWQgvceVxRIbUOehbeA6C5+C2czB8DrrPgfYyJX4MoYw9lGADMkbPg0RVwOUE/RJUyHinjO9/Ca4y"
    b"M8x5cFMJM+88TCeQKgJRzkMdLa15AZZdoKRcIsNzAvJ2WQqaR1rICTGl8Bc5qwMUTQYDuAD1IBfYD0/zL9bN6dQFqnynALJngYjE"
    b"F2H66pdgu4xP0hQfac/dxIfNA+dEPE9YZQYv5UFTMn0af2mVQ+u5+Ke7z5/G34+Ci25/eAwceIwfHsZnu07iX+nxb5LN9iD+owjG"
    b"M7cdpFIsc3GfmO0P7AKX52E821UW9T+ELwKcxJfTktlMEDB1iFaVczNl8WK6l/g9kv1BqUiCMcnFYe1huL3rpFTWOibN2Frz6Boq"
    b"AR3ljnLK6Edqyh2rhClK5cKj383WKqp9DpDSLDH5Wq8sCv9RioGyyLrkdCZgJiwLuM6Jc+zbspmbRjndeYsehlSXyAaSly9zT0rz"
    b"PNJCWzaG2r/govU2sn4CrvY62VwdZK47iKEKwdDWmurj0uW2R6SlY9LynTU0XyXmHY9INV2241Jte5f9uHRV+5h0zU4qYlsfEN3V"
    b"dCyW1kIZFom7Ket14Cq7wKWtDC5ZahOavN6sImeTcs/DTLKS5fUvgPss2+TVIJmAQNXmWu702rnDons32KQOaQf98dMN0i76i4qq"
    b"WQI/zJVUavh6pT7pZvD+D1qAEPU="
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
