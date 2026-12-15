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
        if (value == null || value.startsWith("<html>")) return false;
        Insets edges = c.getInsets();
        return c.getFontMetrics(c.getFont()).stringWidth(value) + edges.left + edges.right <= rect.width;
    }

    static String label(JComponent c) {
        for (Container p = c.getParent(); p != null && !(p instanceof Window); p = p.getParent()) {
            int controls=0, labels=0;
            String caption="";
            for (Component item : p.getComponents())
                if (item.isShowing() && item instanceof JComponent jc && !jc.getVisibleRect().isEmpty()) {
                    if (jc instanceof JLabel l && fits(l,l.getText(),jc.getVisibleRect())) {
                        if (l.getLabelFor() == c) return l.getText();
                        if (l.getLabelFor() == null && !l.getText().isBlank()) {
                            labels++;
                            caption=l.getText();
                        }
                    } else if (jc instanceof JTextField || jc instanceof JComboBox) controls++;
                }
            if (c.getParent() == p && controls==1 && labels==1) return caption;
            if (p instanceof JComponent panel && panel.getBorder() instanceof TitledBorder b
                && panel.getVisibleRect().contains(0,0) && panel.getVisibleRect().width==panel.getWidth()
                && fits(panel,b.getTitle(),panel.getVisibleRect()))
                return b.getTitle();
        }
        return "";
    }

    static void visit(Window w, Component c, StringBuilder out, int[] tables) {
        if (!c.isShowing() || c instanceof JPasswordField || c.getWidth() < 1 || c.getHeight() < 1) return;
        if (c instanceof JComponent widget) {
            Rectangle visible = widget.getVisibleRect();
            if (visible.isEmpty()) return;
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
                    if (!(caption instanceof JLabel label) || !fits(label,label.getText(),head)) continue;
                    String title=label.getText();
                    for (int row=Math.max(0,t.rowAtPoint(visible.getLocation())); row<t.getRowCount(); row++) {
                        Rectangle rect = t.getCellRect(row,col,false);
                        if (rect.y >= visible.y + visible.height) break;
                        if (!visible.contains(rect)) continue;
                        Component shown = t.prepareRenderer(t.getCellRenderer(row,col),row,col);
                        if (shown instanceof JLabel l && fits(l,l.getText(),rect)) {
                            if (t.isRowSelected(row)) send(w,t,rect,"selected",id,row,"","",out);
                            send(w,t,rect,"cell",id,row,title,l.getText(),out);
                        }
                    }
                }
                return;
            }
            if (widget instanceof JTextField f && f.getScrollOffset()==0 && fits(f,f.getText(),visible))
                send(w,c,visible,f.isEditable() && f.isEnabled() ? "field" : "text",0,0,label(f),f.getText(),out);
            if (widget instanceof JLabel l && fits(l,l.getText(),visible))
                send(w,c,visible,"label",0,0,"",l.getText(),out);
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

CLASS_SHA = "5afb8e2346ff0766f1121ec5a0430b0f48693a05e05c345385610136403c28a5"
SOURCE_SHA = "7abdafbbb9fd36cacce488718724a5bd45088e6f1adad691f24fbad13da80fb6"
_CODE = (
    b"eNqdWgl8VOW1/5/McmcmHyRMSHBAwCXKZCOKGjVRhIQgIwmhJAQhKg7JTTIwmYkzEwJtba3F1tra3drJa12wlbbaFpAOQRSIbaH1"
    b"2VJerdYu9tn2PZ+vffuCWpaec++dYTKZRN4jv9zl+853vrP8z/Ld8OKZZw8BuJH+6EEBbBrsCg44CcWbg1uDteFgpK+2bdNmvTtB"
    b"cN4QioQSiwk2f0WnBtc4ovZELBTpK4QHhRqUwjRMJ3iN+UgoWtsbCuu1q4OJfkJBtJfQ4G/JXdvQNXGoomUihwYvC1ysMANeFiU2"
    b"FCFU+vPRVWTxWzMUiQQ3hfUGD2aiVEOZwixcQJgtJNtq48Mh2VSuaxOhcCgR0uOEwlBka3SL3hJM6DHCLH8+fhWdYrjZCnNwIcHV"
    b"pyeawsE4Ly7xZ+9vDPLm8zBfw0UKF+MSQlHOPGE6r18d7N4S7NNXBQd0wsxxXCyreFCOyzRcrrAA/jSb4HCidl0o0hMdNsVoG46I"
    b"1Bkxzs03uFDJq6KxvoWheO/CcHDTwr6hkAcaqhVqsJA9rd81FAyzPKXZOps4aKjY4MIVhLKs9dFYMBGNbTfZzMMihatEv2ksRnto"
    b"YDBsKOPCNQStJbipuSeU0HAty5Zt/FuWhYLhaJ/odr1CPRoI7lC8vT8qswbmeN8bCR7m0BiLDsf1mAc3YYmGpQqNaGKteaZJD4vc"
    b"zkg0EerWzzlNtG+KDgxGI3pEVPCgGddrWJ7G6Lh5DSt45Tjh2gYToWhkdTCia7glBza3rGbfDUdjPctDerhHQ8t4ppFEMBQRYVdi"
    b"lUIbVpuGyewWFykruvLJ6cEatGvoUFiLznS4DTFAaxuDcb3uarYGc2qOdEd7xNcXpn2dRVJuzTa4cSvWa9ig0IXbCBdnAqa7PxiL"
    b"6wkGVzDSE4z1NJnvLJZjbcfyjdexti0TiC2iBkHNHQobcaeJusbtCYmcef7Jl1R0NXqwCd0aehR0cDK4YDKhOSB046kjakKfYefv"
    b"aswbEv0IadissAXhbPuvYcgyXZixUMjytUS7g+JJJskOjNXRkGHumYgoRDFIUN3RyFY9ljBmCLfkxVEug7xYm7hLDHENCYUhbLVw"
    b"lq1L41AobOjuDA4O6pEeQo1/0sw4cZ3Bf5sw3y6IaJqa8ANC+EEhDExFeBM+pPBh3COpwXAI4fLzEophdy8+qmGHwn34GPtzvDEI"
    b"tI1/A0J1v8InhIS2u9mZn1T4lLw5hkM9iX4Z+bTCZ2TE2a+H+voTLnxOSlJ/YiC8WFD4BYUv4iGOiHgiGEvE14Wk1pTmE5KD/2F8"
    b"WUNSYQR/w5AaF8wZz3H+YcAEImYsjMuj5mCD8PmqwiN4lBMb0y6PyqoZ2ZQyZNA9rrATT5gZXgZbdZammxkv8OdQ56y2CJnJ1/Gk"
    b"hl0K38A3uTDkI2KMxw0l14nRJlGfjf0UntbwbYXviD2LctQi2MN6b0KodivsMZwQE4uLGs8o7MP3TNOsDsYMM5VlK5zJd1xl9hMg"
    b"iw4oPIuDpu6doXiI6+Yao6MYtzITqUYwP69wSGqAFoo3Dwwmtms4YoV1xlOc7vWwB4fxgsL3pd6IDzr0bQnB6w8VjuIY69IbEpWW"
    b"mpaY6OWGiRbKJ5KA5jB+rPAi/tbKJLL78mhsgv7nkreGnyj81NKikbfYouFnuXgTga3C8XfssVwpN0Ubo9vEiC8r/AKvmJZv5GIj"
    b"GWKutXN6wSZjvNacbtDwS8L8PPMdoURY7zGpxNa/Uvg1fsMJvNt0nqR+fyBgBsrrCr/D35vZ3YIV1+KAB6/i9wp/ELvLlMFTatwz"
    b"Ulpfl8ubCv8kK0XiFUbMavjnnNq5dBMDNtidaBxKJKIRD97CnxX+xSr+zUaL1SOjL7jw75IRuyV5i3//U+G/8N/s37iRIh/0T+hy"
    b"pk7Y51w7EQCBwGSgmHIknS4rOl34X/Z5d9BoGjS8nYvcDtHLg5N4V+EvOGVGhjG4Qg8anr0kx7MJmbQWmjSMrzPSwpzlajs1JW9E"
    b"pKhAfDHd6DzCQwORpuhQhCPlDNkVOchpNiXmAjM4Z2VKQm50nsEBhg25GTbkGd9jjY+YM6QUTaPp2fu2cvUIS/nIp6AhdRZdQyEV"
    b"0wyNvIpKaCab5b2XmHgzB8SOgffYp8FDZTRLowsU+Wg2x9SU1Jzes8wU4at4a8EUynBDmiYU09GFiubKPl7ms0zvDQ6FE+l5kWS+"
    b"oovoYtNg5jadwfDQhJOA1YsX0qVUrtFlii6nBYRLz0MI1jANtuzhrLK3JCdXGrQNEzffsCEQmCTznaQKRZVUxeWYW/Wl6S6qxJ/b"
    b"DHEioRpaqFGtoivoynSDYGzTahwXbQPBbVY+CgjjqxRdLUiWHLwmOmzB+CTVKbqWrjPHTcUExD5etyEvjKWluF8WNii6gfhgUZRZ"
    b"mDZUhT8QOF/HnqSbFC2hpcxnMKYPcmk8x+dG/3kxmcKaTYqWUTPHaCjOOrfrYVZD57RnZ3hvcNHNnIPj1qCLAjzezYw9OE4rFbWI"
    b"tUS59u5YNBxu6+3lKs9zeEEI2hStlnTr4XTL5zIzMR3Hn13UzlbvlcLkorXMMWEWVlqn6FZaz3NhKYCE6kkra55u0EW3enAC1wuj"
    b"2xXLfUemu51Q9BryWsNFfNJwm8qapYA2KeomNoZjK/cW7POm/0styJO/uwJyqD9BbXLpU9RPIQtuGY9elBPwLaH4OOw0aLSFU8X4"
    b"doVpPLQZNmEbURSVMDf8YnkukNAHCukuimkUV5SgIW7Lp9qEp6UPyRnNCuTFOZYV0jxxHNiwIa+pNRrO0aEjNKDHvCDaruj99AEW"
    b"3yzIq/VYbzQ2IIi8ZqpPMcJf38q8a5ca60QgXXpFD22luxUc9CFOYv7Ae1Cze5j+HkUfkS9VDqPhd9FH2UnyLSOm3zWkxxOF8NB9"
    b"ij5GH+dSHNPj0fBWzqJ+/3l+ZPLQJ+gBjT6p6FP0oPWp4hzJcr7I5xquN3pCD/Q2b2PZ4udKYY72G+SoxX4vp88q+hx93jy3m9iM"
    b"G6m9awJkBdlfVPQQfYnxznot07k1CwvxBFLhXy49VznelMI8Ipbkg43G+YuTSqeLvsq9U4/BwEWPWnaSsyWr78at9LiinfJRwLW2"
    b"fePS9qZAQKOvpY/lGVXaeIH5GURs86SiXfQNZjUcCyX09Ol8OK/+2d/B+oOxdnFQpDtdUvJ9I+hqmWzv/N5y0bf4yG56P87wjesa"
    b"PT1Bg6bo4HaTi5u+Q9/VaLeiPbSXw3k8XeZLSIae9Vza0dYaaNrY2tbJefiSlvda0SBb7FP0PeFfvKZ5dcvSpuaNzbcG2jsCq24W"
    b"C+5XNEoHOLMORAWZ66cw3fixXONkbZrXOBodTAPY8EHztm7d0sreZJzlNS5ZA9z4T3Ji7OTCwxp2b2kNDhplS6MxJu3KnzS+Tyjo"
    b"4hpUHA4ObOoJllu8y6+cNDw6JxJfQbhqCoPkpobmrUbB6dTox9YBIz+JRnx6804MNhagMRpNyFlkkM/S/dGeeDGcRU46LmH4M0U/"
    b"oB8WE5/P5vunFoCXvCxLfqHoKB3jt1c99Et6TaNfKfo1/cbqYE3zml+Xa1sMzXnXYC9n02hsO4NtIPvtpWyfWItMIVcw6jgRlbdE"
    b"o1uGBqc+o4xb2LF9UP//TZpbTr22YuJsUzAcbudEwZZWgQgnceODt+RQzfrWpxG3KZedl6Ia/d469ExOygnPJMaVfFosgPxTIPnj"
    b"Btev5/htBr8R3x2V+0F7DAI3PU+HrOn5vEiWlVTanoc2CndL1bMoAkZRYhK7JDdbxI8yqYPvscoUfCnMbeH7pa1V3ooUqkYwp8pb"
    b"azx4zekrvVfzaxKafRfstsWVY6hL4uLqo5hbncJ1SZRVW2Q3ZJHV2eeOwFVqT2J65SgWj1jDT/OuRIf5Ogeu01ioQdNQbltCp3AZ"
    b"ydVDniWc2eUTuSXsvSysk++rWJplI3DYnmYJbh6Bh2+BJBx2eV+ZRG3lEaxsqUqhtbX60GIWoNQ+dyd81aX2RfUOn4OFMIh32GnX"
    b"2TezBLkETvc0OosyODQ0a1ip0RFiS5eeZRsRD4nx5GuiJc9s2AxHTB/F+yr3Yl0Kt6cQ3G0aWU75Ft0BpvPw/RGfdhQun/MY7Huq"
    b"Kp+Eh83VtwuqSu5sm4F6t89lWTqFu4rdKQzXpB9K7Sm833xypJ98zlHcnSbwadkv7n34SIaMXz6efqnehweynh+UZw8/r9uTsYMb"
    b"dg8KV2hscJd8jLLUWMvmt/P92qqjLLP3syl8Pmk4IYUvrark61dSeIyt/rWaffjWnXz57p2y2RMTHK5gnyZu1vCUeFjacnMLuo8t"
    b"Vcj3a5nb3paqo7SwagzlI7TAdqNtsTdVbxenig8P1TltdVqpVurciYd8jlJtUb3L52JYJHGPzzWGh5PY5nMdwcNsUtZ0NIXnRtDr"
    b"c4/hcBIrfe4jOFzv8fFPCmMGwSh+kMQief8Re8ZtTOw2Xo9hofGWwksjuHSHjYy3etapTPgdH0Gh3E8k4dxRQDs0BtVmEb/qSRRf"
    b"aH8MhXP54vTZd1cZYnVUiVSsQgo/r9d82hheTeImn3YEr9Y7ZXTUZkvhtSSqjBc2oNx/+xjm+Bw+ZwpvGMOGuG7jfTfb5I8tu868"
    b"7E3tzpj4BnhOCYpXnsVFcGl4mB+JJMZMSJ/BRgPiPH74XcwvegcFb8Mx822sexfyF1I+l5gusQ8wHGYCtpurDOvOZi0CIyjht3+w"
    b"P45Cvv+jfacAWrQr+JOhnd3HYB01lXwuyZM++xjeSuIan/0I3mI1We4/JXG5z3j6VwlJVmdWJb87vP9ms3lTxnj1KP5DOJ2z07KM"
    b"nSwjXeVziIXshoUu99ktC6X52Znf/6T5vWHyG8PJJG0WSU7WO2tsty2039nVVqcJxTsCoqPsT0bS6RGW21bnLhUrE3ZSnc9V6k6R"
    b"jXHjSpHGKCDXCJy7aJa8F5a6D1BRAeoLfYUpKq1XPnUMBuUceWbNeHiezVYgdJdoqJ/mm2aA8TXfNAHjdB//CBg9LLuwxRHjvb7I"
    b"5jNg0Zci/yhV1xWXFotAi3biUZ+ztLjUbUvRNfUzfDP20fVsDOOCB+98XFjczZCZYYmJzWJtWZCievO2uN7r8xpCrPJ5RYgSH/+I"
    b"EDMMA14n9ClqtFwzo4SWc8QVe1PelJjSGlshY74iY6EM7yjmCLh9h5t2nTlqOP648GdzHzccT7eMMNyNp1bLUVdUVhnYplVJzJD7"
    b"+xjbJbRmF5wl1GFjA4xSp7Eg7UEWuUZYHhaW4rmxjM+ZVQltSPt8LL2Cw7NNVpwwhehKYomwvc2EFvO7QqB1WAAg3k/zm23y25gW"
    b"wmWxFLhzpbma4b7ShPuEtHSBlZYqfa7qmlEKGpnhzUyWpZmYMw+ncaERhP3X/wVtZ1Ct4SRH6RmcQgFnSMZJ/2lcpFGZRpeexjVG"
    b"yB4+jTIOZJ6u4ml1Gm3m8Nsokzrl4SpqDHBj8oLJ22LKYf8uHG8DZ7mx0PKRHZf/SGEO95/lbD8JkT1DxHK8i6IrT2ONhhM8dJa1"
    b"s2cvks3mSALK5pOuqzKVQw35JnSHVXAWS8vDd39linQp8ynqPcYnxN3ycJA2r99PYX4cKLDZDtCgE+fSnx0F06nYI91vpiuyG7xK"
    b"DtLW9cU9lc/SNmA/fTBFHza6IibmvtcqQ4s457l58JXKErr3AO0owCjdL/ngIGK86adbR+kzq2oO1XFz4yh1lHL+G6opdSwyE9t1"
    b"RrTdIY+ZXkgwMYLpgqEvGNM3yfsCwe5B9K8XdKXoYbl8eT8lS+grgl8zyuzPeXi+jYHJxNU+lyDJwUh6gGV7xJBtVU31XnrM9jw9"
    b"MUpfX1fD4980xh3P01PrbXvp2+3r7XvpmfZRSq3jQty6x2gPi/AyPYtinDDuptnq4S4+Cy+cGsOIfmQ45UXx1CnMYj+dwjzyvwMv"
    b"V4qzuBYFJhV3RsyA8foScyjj+yuw0U/op/wrTyfo5/z7W57z8r6bsIZe53b1d/QG/QG+vwIlQA2C"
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
