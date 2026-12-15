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
                    String kind = w.getClass().getSimpleName();
                    if (!kind.equals("LabBrowser") && !kind.equals("LabEdit")
                         && !w.getClass().getName().startsWith("org.isf.laboratory.gui.")) continue;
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

    static String encode(String text) {
        return Base64.getEncoder().encodeToString(text.getBytes(StandardCharsets.UTF_8));
    }

    static void send(Window w, Component c, Rectangle r, String kind, int table, int row,
                     String name, String value, StringBuilder output) {
        if (value == null || name == null) return;
        Point p = SwingUtilities.convertPoint(c, r.getLocation(), w);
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
            if (p instanceof JComponent panel && panel.getBorder() instanceof TitledBorder b)
                return b.getTitle();
            for (Component item : p.getComponents())
                if (item.isShowing() && item instanceof JLabel l && l.getLabelFor() == c
                    && !l.getVisibleRect().isEmpty()) return l.getText();
        }
        return "";
    }

    static void visit(Window w, Component c, StringBuilder out, int[] tables) {
        if (!c.isShowing() || c instanceof JPasswordField || c.getWidth() < 1 || c.getHeight() < 1) return;
        if (c instanceof JComponent widget) {
            Rectangle visible = widget.getVisibleRect();
            if (visible.isEmpty()) return;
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

CLASS_SHA = "da8c632e32901114a9bed6a58f62c2a43792de179d3227436fd9752248c47309"
SOURCE_SHA = "b44afe77b34f111913598270ab73f78c67fd2df71b2de50819591e0cdaa778bd"
_CODE = (
    b"eNqdWQl8k9eR/491PFl+GB8Y+MgBISSRL0wIcVo7IWBjQFQ+io0Jdlr4sD9jBVlyJBlD0yRNS5o2bdI0bWjtNmlx2kKbtCGUChOK"
    b"l3Q3yW63e99X9+pud7d7nwnL0Znvk4wsyw679s/f8d7MvJn/zJuZ9/mHl1+bAnAPTfpRAJeCW8MDL6HkAfOAWRcxo/vq2vc+YPUl"
    b"Cd67w9Fwcj3BFajsVvDNIOpMxsPRfUXwo0hBayxAMaHMno+GY3UD4YhV12EmBwkFsQFCYyCUy9vYO3uoMjRbQmMZK1yiUYoyViU+"
    b"EiVUBfLRVWbJ2z4SjZp7I1ajH4tQobBYYwmWEpYJycG6xGhYFpXrjmQ4Ek6GrQShKBw9ENtvhcykFScsCeSTV9ntxzJcp3C9xg24"
    b"MYPJCEupazITVv06gn+flWyJ9sX6Rcz1gbReWSSr0rONhViBmxRWatyMVYSbpq3qGzTjCSvJuJjRfjPe3+y8s5KeHV2bd7+HLQnN"
    b"Ik4Tsc0Kt2rchgDBx7o0HUqKeTcG5map7G3yowrVCjUatVhNWDqX0oRiy37qijleIywO9DZVzvamH2twu8JajTuwLhMd5miybjvH"
    b"F9NFLMac9QvF+sxkOMaOLcuAJVQdsXA0aTuwXuMusM26LxY9YMWT9gxhW+AqcXNsaDgWtZghV0A+mjyrFKBBoxF3O5A1R8wEQ1Ye"
    b"yDbLHmTS9bhXYYPGRjQRFubMExYwf2d4aDhitZlDbOKiQF5sNqFFYbPGFmzlYMslaBoJR2ywvebwsBXtJ9QG5twvs/ls+dtE+Psk"
    b"BJvnJ2wVwjYhDM5H2IH3K2zX6EQXoxQy9zZbkQgb7HXigXDrNanIUd+NnQr3aexCD4fTTF8Q6CD/BYXqfo0PCAkdKuRY2q2xR948"
    b"o+H+5KCM7NXokxHvoBXeN5j0wZK0NZgciqyXTbBPYxBh3pCJpBlPJnaGJR9V5FOyx4/9iCgMaUQR44jOzhPbpgOHUMjODUadrVie"
    b"Ha3OYKPIeVAjDp5XTLs5Jlyl2ZQyZNONaBzAKAOQpmu1WJs+ZrwtkEOdw50mZCGH8CGFhzQ+jIc50PIR8RZL2EbuFNDmMJ/BfhQf"
    b"UXhM46OC58IcswjuiDWQFKrDGo/bTogL4mLGExqfwCcdaDrMuA3T4myDm1kbMxzlGFL4VLbwneFof2xUZDyl8TQ+48hoisXtyL8h"
    b"LSPjhr32eJ0zzaI+S1ieZ74rnIxY/Q6VH8/gcxqfl40q29qe8+MIvqDwRY0xjGenpWk9nT087fWEFIPK3nyJxI8v43mFFzS+gq/O"
    b"lHU1ZMKJzsHYqJ0puZT2KEykKacDjPeSFfHjKL6m8XV8I50WZXBzLD4LzauLH8VxjW/iW04MdYcTYa5R2+3qPYNnOuHaOflljW+L"
    b"tiqcaBkaTh4SOa9onBCUJGa7rINJAekJH75L4H30vZzCua2DE90oI7w5bEX6BYPTGpM444CcDjQ2NShTZzW+L1Pi2q1WJmiOK/xC"
    b"LgpdUmH9mMLrGj/ALzpG2YNbLdMOiZU5IZGUyTSjQ8MGviEeeZPr3fyUstAva/yK6FZsuzsyMhRtjo1EkyLjVzV+hF9zIsFhcHBd"
    b"Mp0jc4F9A8cF3d/U+C38NkPR54RT4morMZNDks4b+F2N38PvZ6vQyrk0Isk0n622AVl0jUX4Q/yRwh9r/An+lBF6dxbHFc6AQBp8"
    b"l3XYtB/jzxX+QuMv8Ve8L+el5mSXhViUr+K42+YxhotIhtBG8ScafyPrlLGcTdaAORJJZuZFk59q/B3+3gHMWabbjIzMqrNOF8vw"
    b"/Az/qPBPGv+MfyHcfA1KsIWZuMseztrRGwKh2YHbOHvxnp5gcI6d24F/0/h3/Adn1oGwZJiNOTJzG5rsfD1XNE3hvzT+G//DFS8e"
    b"G92Y6ZPKA7ntjuzMd3BB4X81LuJSpgbba7TaXbtryOQq7AmwAUERfEVzJjjjJKbtsdH0NpmiAk0ucjvjDlqySQzm68m7TaRq3y+M"
    b"SpOPCrkaTDNm0K8MBIPXGi1TVKRJ0wKWMxy3hrn6XJVzT+CahMzhIh8tZN/0MSU7i0o1lVE5DyTsXuypLESdItY4fyt6FYDZ3gwG"
    b"5/LwvCOZvozPZlSR27FICneSMy2iJZqWiu8E6s6+eCwSaR8Y4LLOc3hFCK7TdL0UBD8XhP6wDZQM36hpuQxzAWuxTz/9PrqJg2JA"
    b"BPvoZoYjaZeKDrpF0610G89FpGgRauaM5jz9oI9uVVTFrUkuy95YU+ygnyrxvKxRq2k11XFiTVgRhtO62hPP4mmcw6W3szEONx83"
    b"ROYdmtbRnaz3Aa6dHLjN/xfH5nFGb5APiFRJ18nlPZreSw3pPTMdlityUmEonJixARoV8SGkdGZ/wDR+aoRLxN6raYMkQNudaSiC"
    b"SWuoiJqoWdEmTS20mZv5+RbhaekwckazUtz6HGSFNE+GC/b05IVa0dYcG7rCQ1a8DETbNL2PQqy+aXuhw4oPxOJD4s075zvWi3zr"
    b"AMuu22jziUKW9JR+2kJtGh5q5/QeCL4LtbhnC71f03b56uGxDwY+4vNMEUfu6rj14IiVSBbBT92adtJ93BDFrUQscoDrSyBwjR8s"
    b"/NRDvYru1/QB+iCn35kkm/nC+b6YK7GVtIIDLQdZt6wmIcf6Hjmgufx4kkxNe6nP+bzgxGbCLnq9s0KWqfG8jwaYlpvIJq4FCamd"
    b"igY1hekBObE9OGLK0W3GaSDt08oeH/EWVswq2YDPuxTVFMt0h3Ko9dGDrHAsvm91ODGwmpGLxc1kLH5o9b6R8GofJdJwysGVUSrE"
    b"ChrRdEA+cfh2dO7e2NkcDCo55S2daXE7M7QP23uTIfyQpofowyxqNB5OWplvDaN5Yco+pQ+a8U7xY7Qvk23zffHoDc21dn6n+ugR"
    b"gnaCJMFRnrAUfWSWBc2x4UOOlEL6KH1M0WFNj9PHedfPpJv+rjNNz3Zu7GpvDTbvbm3vbuG+LPRuHI2yxCc0fVLkl2xv6QhtbG7Z"
    b"3XJfsLMr2LZFEPyUpk/TU5ymh2ISwLvmgW7mWC44WYvmBUfRZzJxbvug5WCflbbK3Wx/GlBcnoe4G57jANrNjTZb2Le/1Ry2S7Si"
    b"55i0N39u+QKhoDfIRkfMob395qq07FW3z7mLumcTryHcMQ8guRmk5YBdvbjYPp8+DeUnUfQVbl1n70lWoCkWS/JZ3Bzmo/lgrD9R"
    b"Au9CL70odehrmr5IYyXER7/lgfkVYJbjwvJNTeP0JX57yU8v07cVfUfTK3QifQRw4HU+aNaFbMt5VXOAky7vUw62oey3H2X7JM3k"
    b"KLmVo47z1apQLLZ/ZHj+vmQGY9ehYev/N+ksOT9v5ezZZjMS6eREwUjrYJRzvf05TlKtSn+5VHSKcMs1GaoolT5Azk3KadQhxu3c"
    b"zhdAfvwg+Z7OZe4ZfivlN26b4ak6DXrVJiikz9Kz6enlzCRs5VWuc1CTKAxVv4aF4JN0uUPsk09taeJlcNmyiidhVJ3E8hRuSaHy"
    b"hEMnzWma7jjT+fn+rKHehM/wvgX3q9U1KdRVTeLOhkLDV5XCe1O4J4XmksIUgrWZhwp3CiHnyZN5MryTaM8QGCr7pfAUdkyT8Utv"
    b"5qXmFD6Y9WzKs5+fd4pNRJ/jqxsFfrGOzz9prXcwEG6+31X9JnR1WX8KA2PwuF5mZR9oq+LrcArJ6hQO1p7CI3v48rE9ss6LUO5j"
    b"cLtenhat4V5AF3GLwqMbuNpIV5peYpKXUHx/mqV9PMTrPF79Op4cxyN82z+Gm6rPY38rA/XpBrfhfh3PjKHYcJ/HM22M0LMneO3n"
    b"Wmum1rvq3RXuGyawoabCvbbBYzBUXxpDjeF5HUfHsMrwnMfRBq/hTeHFqm9gkTwcS+GlcRTK43dOHHbTsSvnWdqroWNXHi47eWJa"
    b"86XwXoRH4UjdZfgVfZ7o7rfhuQD5zwv3qI4VrrMoxCKgYKLaXngZK39qHOX8lnIfRRHfX3NPiMvFqILNYpTYk8I5R9mXxnhS7Jsa"
    b"o5DYN9XgrXXdv9q9p7e9XomO5xt8hu9NFBm+FH5pnKld9YUVtvZvTdBSw1fBjv1hg1+mf91gx/7GOLzH8I68/05F4Rn8QQEaioyi"
    b"FP6sQRv6LdiUfy3PhleG/9blKhC6f1BoWGAssHE7aywQ3IoN/mWUDP8k/tUWO2G/Nyx0MS9rX5fCf07i7fqSihJR6PIEHjO8FSUV"
    b"ha4UUUOpUXqK2ErnAnPPURGx2/AYpRk1QyzHZkhR+uZvKDPKbCXWGGWiRLnBv6JEKSvBCFcxS2k5FVcoXnShPVUzSSWHS9iRDx0u"
    b"pGOXfyKA0qIxtDGgtMh2Py0ex72G/WQYHlvSmqpqVoUHlo2hVO43jKGwnFYcg7ecVrrYxElaZTOIfPGRrZQ7HVF2/KRFLRNR5RS4"
    b"yuQoJXpUjqFd9Kh09KgewwYhqmlQhkqLVCKSvSyeyRG5JiPSlxYpkXRkDOs4ko44kfScRNJUvddVrxgT7wSWGp4KtbbBV2X4amon"
    b"ae1hxdD8dHq7k8LSG3EJ1yvsV1hzGTVKzv94AxdRwHt1JQ9ewgqFHyv87BLuVPiywtFLWKy4Y70o/5Naoy9g6xVOrH6FJ+3pTYqO"
    b"OOLSsjg1XoDnbeAK7oXKQ8ZnXVdmeM0VyQX5idzTRLz8BSxcdwnbFVXy0BXJXNlMsth18M2Uc8Teus5UDjVvZD7AptPReqkSfA9U"
    b"pah+HH6+3fUWn2JOyMNZatx1mu7hx/UFLtcZ2ujFiezsWUwlfmkYpguJ25ZVfpa27Crpr3qNgsBpak1Rh11ImJhbBYeYj/ReziHA"
    b"D6rKqfMM7SjAJO2SfX4Wm3jR3a2TtKetdqre7ar3VHgqOJuYtRWetU409du7aJsEnBQRialyslK0bxwr5XG//bjEmaehcuK8PWDz"
    b"LHZ/37/L5WrnuGNJNYZPAsXDgfIC6xG39WirrTlJSdc5Gp2kQztrefxhe9xzjh7d5TpJj3Xucp+kJzon6cmdnPVbX7Wr50Kcp6dR"
    b"gnP23YGoEb6SKyiDV0kqdRzwgnjlIpawTy7iDnbuOyjjBHsFd6HAIeNIZQkck19lEYv5/i246ChN8J88fZ2O8Z8AWsYLV2EZneRy"
    b"/l36Hp2G8XOC9su6"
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
