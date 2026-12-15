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

CLASS_SHA = "5d7ab35301c4eeccf6e66a5e5ca3f01e69e9c1d2b486e5cfa46ea65138d4cf0e"
SOURCE_SHA = "808282c604468eac537283b7c12e16078b9f8cea01e08795f77454537a86e280"
_CODE = (
    b"eNqdWgl8VNXV/5/M8mYmFxImBHwgiIowZCGKipooS0KQkYRQEkBIFYbkJRmYzMSZCQFbq7XYWlu7Wztp64KttNW2gHQILiy2hdba"
    b"UlqrbW1t7Wbt8q1+X9Wy9Jz33gyTySTyfeSX996999xzz/I/5557w3OnnzwI4Dr6uw9FcGhwKrjgJpRuDm0N1URC0e6alk2bjY4k"
    b"wX1tOBpOLiA4AnPWaPAMI2pNxsPR7mL4UKxBKYzDeILfHI+GYzVd4YhRszKU7CEUxboIdYGm/Ll17SO75jSN5FDnZ4FLFSbAz6LE"
    b"+6OEikAhujk5/Fb1R6OhTRGjzoeJKNcwSWEyziNMEZJtNYmBsCwqz9XJcCScDBsJQnE4ujW2xWgKJY04YXKgEL85a8RwUxSm4nyC"
    b"p9tINkRCCZ5cFshd3+zkxafjAg0zFC7ERYSSvHHCeJ6/MtSxJdRtrAj1GoSJw7jYVvFhJi7RMEthNgIZNqGBZM3acLQzNmCJ0TIQ"
    b"FamzYpwdr/OggmfF4t1zw4muuZHQprnd/WEfNFQpVGMue9q4pT8UYXnKc3W2cFA3Z70HlxIm5cyPxUPJWHy7xWY65ilcLvqNYzFa"
    b"w719EVMZD64kaE2hTY2d4aSGq1i2XOPfsCQcisS6RbdrFGpRR/CGE609MRk1McfrXkfwMYf6eGwgYcR9WIhFGhYr1KOBteaRBiMi"
    b"crujsWS4wzjrNNG+IdbbF4saUVHBh0Zco2FpBqPDxjUs45nDhGvpS4Zj0ZWhqKHhhjzY3LCSfTcQi3cuDRuRTg1Nw5lGk6FwVIRd"
    b"jhUKLVhpGSa7WkKknNNeSE4fVqFVQ5vCaqzJhFs/A7SmPpQw5l/B1mBOjdGOWKf4+vyMr3NIZtqjdV7ciHUa1iu0492EC7MB09ET"
    b"iieMJIMrFO0MxTsbrDaL5VrdtnTD1axt0whim6hOUHOzwgZstFBXvz0pkTM9MPqUOe31PmxCh4ZOBQOcDM4bTWgOCMP8aotZ0GfY"
    b"BdrrC4ZED8IaNitsQSTX/qsYskwXYSwUs3xNsY6QeJJJcgNjZSxsmnsiogox9BFURyy61YgnzRHCDQVxlM+gINZGrhJHQkNSoR9b"
    b"bZzl6lLfH46YurtDfX1GtJNQHRg1M46cZ/LfJsy3CyIaxiZ8jxC+VwiDYxEuxPsUbscdkhpMhxBmnZNQDLs78QENOxTuwgfZn8ON"
    b"QaBt/BsUqrsVPiwktN3LzvyIwkel5RoIdyZ7pOdjCh+XHnePEe7uSXrwSdmSepK9kQWCwk8rfAb3cUQkkqF4MrE2LHtNeSEhOfjv"
    b"x+c0pBQG8XmG1LBgznqO8w8DJhi1YmFYHrU664TPFxUewIOc2Jh2aUxmTcillC6T7mGFnXjEyvDS2WywNB3MeHYgjzpvtk3ITL6M"
    b"RzXsUvgKvsobQyEixnjCVHKtGG0U9dnYj+FxDV9X+IbYsyRPLYIzYnQlhWq3wh7TCXGxuKjxhMI+fMsyzcpQ3DTTpFyFs/mOd5n9"
    b"BMikAwpP4ilL9zXhRJj3zVVmRTFsZjZSzWB+RuGg7AFaONHY25fcruGwHdZZT3G6NyI+HMKzCt+W/UZ80GZsSwpev6twFMdYl66w"
    b"qLTYssRIL9eNtFAhkQQ0h/B9hefwAzuTyOpLY/ER+p9N3hp+qPAjW4t6XmKLhh/n400EtjeOn7DH8qXcFKuPbRMjvqDwM7xoWb6e"
    b"NxvJENPslTMTNpn9NdZwnYafEy4oMN4WTkaMTotKbP1LhZfxK07gHZbzJPUHgkErUF5R+A1+a2V3G1a8Fwd9eAm/U/i92F2GTJ6y"
    b"xz0hW+sr8nhN4c8yUyReZsashr/kq9/aEY9FIvUhFuR1/E3h7zJDgNISD7MVzWTtwb9zXPfE4uFbRcCI+Pc/Ff4L/83+TZgp8t7A"
    b"iCpn7IR91rUjARAMjgaKMXsy6VKK4//JqxEWb+LADHUk6/uTyVjUhzfwD4U37SKn0SwlO6X3WQ/+KZm/w9L7FEOnI2TWHhrO5AdA"
    b"m0zz4TSRoiJyWHYzO5cZIRMgF+UBJCmD9kSLps5HLq6EiEv+6WNTykIeRd6Mgxpikf7eaEOsP5pkHlSsWIpxVm1jTbBifHJ2Z8kL"
    b"cl73AKOPuJR/mSYML9WGBR4zL1M0kcpz123mTSgiu1AhBU2pc+jqimkynaeRrmgKTWWzvPMUC7ZWh9gx+A7rsD7TaLpGFyiaQRdy"
    b"aI5JzbtEjpmi/BRvzR5DGa5rM4RiOrpY0UxZx898lhhdof5IMjMuksxSNJsClsGsZdaEIv0jDhR2SV9MFVSpUZWiauLy/+JzEII1"
    b"zIAttztn91yUl3JN2rqRi69fHwwWTKAeulTgHwlzGdQp6Jun6HKSopfL/8WZyqwskF9gcXKi+XSVRlcruoZqM0WHuWazeQR19Ia2"
    b"2TkuKIyvVXSdwFry+qrYgIVp7l+oaBEttvotLQXROs9bXxDTUqbcLROXKGokPlyUZCdmrDYnEAyeo5eZzzJFQeLzRklf3Ojj7fYs"
    b"n+sC58RkFNMK7yZFzbSCAzacYJ1bjQirYXAqdTLW13uIjymehN3poVXc38GMfThObYpWi7VEOSt9t3R1ceXAY3hWCG5UtE5Sm49T"
    b"G5/1rCx1HP/wEB88XF2y2XnoZuaYtDZr2qgoRJt4LCKbKqFq1N26QIXpoZAPJ3CNMOpSLHd3tmIesZHWjQK0MIe7pWxYsvNC2qIo"
    b"Qr0s0VauV9jnDf+X/aXAntAelIuCE3SjPPoU3UJxG25Zj87Ii/6mcGIYduo0kupyeAnEND5KwCFsBxQX0wHbL7bngkmjt5hupfdo"
    b"9F5Ft9H7uNQfaxEeltomrzcnqhfkWVZICwR1cP36gqbW6I48HdrCvUbcD6I7FX2AdrD41ua30oh3xeK9gsgrx7reEf7GVuZds9ic"
    b"JwIZUTNL3k4fVHDRhzijBYLvQM3uYfoPK7pHbr9c5iHCQx9lJ8n9SNy4pd9IJIvho48p+jh9ghNT3EjEIls5pQYC53hx5aNP0ac1"
    b"+oyi++iz9vXHWZKl/JArIN58jKQR7GrcxrIlzu6Ledqvl+Mb+30mpRQN0uetuwALmwkzz7ePgKwg+4uKHiA+sHhZryUGl3sRIR5B"
    b"KvxnSh03E6/JLv2IWPJLrDbnL04qazz0KNcpnSYDD33FtpOcV1l9L26kryl6TC4aPKtbNyxubQgGNfp65qifVaWFJ1hXK2Kbbyra"
    b"TXuY1UA8nDQyJ/6Bgvrn3q31hOKt4qBoR2Z/KXTv0N402tqFveWhJwjK8n6C4ZswNPrWCA0aYn3bLS5e2k9DGh1Q9CTxYWfGcLrs"
    b"7UqWnvVc3NbSHGzY0NyyppFrjKZ3mlEnSzyj6KDwL13VuLJpcUPjhsYbg61twRXXiwUPKzpCz3Jm7Y0JMteNYbrhffnGyVm0oHE0"
    b"+k4GwKYPGrd1GLZWzgbzfkDjLauXDxOjnELX8MbDGnZsaQ71mduWRs8xaXvhpPE8oag9yEpHQr2bOkMzbd4zLxs1PNaMJOZq4vIx"
    b"DJKfGhq3mhvOGo1+YhfzhUk0eoHLsJHBxgLUx2JJqfv7+HzeE+tMlMJd4qafSxj+QtEP6Uel9DIf0QJjC8BTfi1TXlF0nH7Mrd/6"
    b"6FX6nUa/V/QH+qNdzlrmtW6sa5pMzXnVUBdn01h8O4OtN7f1fK5P7EmWkMsYdZyIZjbFYlv6+8Y+9wyb2La9z/j/DVpLjj13zsjR"
    b"hlAk0sqJgi2tglFO4uYluuRQzb4/1Oh1wiXnpKhGf7VPQKOTcsKziHEZn0CLIP8USP5gwvvXd7k1gVvEb1fFftAek8BLR+mYPXwB"
    b"T5JpZRWOZ6ANwdtU+SRKgCGUWcQeyc028YNM6uJ3vCINPY1pTfy+uLnSPyeNykFMrfTXmB9+a/gy/xXcTEFz7oLTsaDiCOancGHV"
    b"UUyrSuPqFCZV2WTX5pDNd04bhKfcmcL4iiEsGLS7H+dVib7Hz6nwnMJcDZqGmY5FdBKXkDx95FvEmV2u3W1h72Rh3fxewdIsGYTL"
    b"8ThLcP0gfPwKpuBySnt5CjUVh7G8qTKN5uaqgwtYgHLntJ3Qq8qd82pduouFMIl3OGnXmddyBLkIbu84OoNJcGlo1LBco+8TW7r8"
    b"DNuIuEuMJzeUtjxT4DAdMX4I76rYi7Vp3JRGaLdlZLk5sOkOMJ2P3w/o2lF4dPcxOPdUVjwKH5urexdUpbzZNr21Xt1jWzqNW0q9"
    b"aQxUZz7KnWncan25Ml+6ewi3ZQh0Lbfh3Yf3Z8m48aFMo2of7sn5vle+ffy9dk/WDl44fSheprHBPXLBZauxms3v5PdVlUdZZv8n"
    b"0vhUynRCGp9dUcHPL6TxEFv9S9X78LWN/PjmRlnskREOV3COEzdreEw8LGW5tQTdxZYq5vdVzG1vU+VRmlt5BDMHabbjOscCf7rW"
    b"KU4VHx6c73bM18q1cvdO3Ke7yrV5tR7dw7BI4Q7dcwT3p7BN9xzG/WxS1nQojacH0aV7j+BQCst172EcqvXp/JPGEZNgCN9JYZ60"
    b"v8ee8ZoDu83mMcw1W2k8P4iLdzjIbNWyTpOE3/FBFMv7RAruHUW0Q2NQbRbxKx9F6fnOh1A8jR9u3bm70hSrrVKkYhXS+GmtpmtH"
    b"8FIKC3XtMF6qdUvvkMORxi9SqDQbbEB5//ohTNVdujuNV81uU1yv2d7NNvlD067TL/jTu7Mmvha+k4Li5WcwAx4N9/MnkcSYBenT"
    b"2GBCnPsPvY0LSt5C0ZtwTXwTa9+G/NWVzyWWS5yPMxwmAo47K03rTmEtgoMo49YfnQ+jmN9/cu4UQIt2jlmmdk6dwTpkKfl0igd1"
    b"5xG8nsLFuvMwXmc1We6/DmJihe7UXf5/czj8aX+6agj/IXRvpHCl0L1h0f1vCrN08+stCV1We3IFt13+t2Wa2W/NzLXnkqw9bWNe"
    b"rrvEkk7TkrN4WcuSGX4ixskMv1czkpxO0W0iyelad7Xj3XOdG9tb5mtMQRCwHWW/e9LkHGT9HPO95eIN0nZSUPeUe9PkY3zx8HhG"
    b"C5UMwr2LKqTtL/ceoElFqC3Wi9N0fq3S1TGYlBfJN2vG3Zc4HEVCN0dD7Th9nAlaXR8noB2v84+A1seyD0JnprqvjGrKtawRd+Gw"
    b"SVJb4tBNRHWn6bIhunJ+aXmpyFi3Ew/q7vLScq8jTQtqJ+gT9lE928d84N6ND7OwuI3RNsGWHJvFATIhTQ3W6/pav+435Vqh+0Wu"
    b"Mp1/RK4Jpk2vFvo0Lbe9NaGMWjhYSzMi2n3vkj69xJwo3TtKOXhu2uGlXaefMDFzXPizB46bWKDWQY4U82uN7btLKyrNsKC1KUyQ"
    b"93oOizJq3wV3Gd3kYAMM0QZzQsapLHK1sDwkLMXdR7IwYFZl1JGBwZHMDI7sFplxwhKiM4VFwtaw0Mb8LhW0HRJMSArK8Jti8evJ"
    b"COGxWUqksF2u4EhZbkXKiIx2np3R2LlV1UO02Uwqr2UTNJ2HadNxCueb8dsz+5p/ouU0qjScJo1cOIkizq4X8cgpzNBomkYVJzGP"
    b"w/2k/KeEQ6cwifMAU1QyhTqFFjMRHHoTk2Sb8/EmbHZwXfMDi7/Nl7PG23C9CZzhukQrRHZc/m+H1d1zhjeLUYicWSKW422UXHYK"
    b"qzSc4K4zrKEzd5IsNlXyVy6fzLYsQ3nUkCulbnu/WiAVE78DFWmKSpWQptgxPmDulo+nKLFuP/Xz59Yih+MAbXfjbPZ0omg8lfqk"
    b"eM4WVU6TV9lTdPu60s6KJ+n9wH66K013m0UVE3PZbO9i8zhlernzxYoy+sgBurcIQ/RJSRNPIc6L3t88RJ9bUX1wPtdGrnJXOafP"
    b"/upy1zwr311tRtzN8pktpQQXgxgvOPqCObxQ2rMFv0+hZ50gLE0PyePh/bSzjL58NqM6n/bxeAuDk4mrdI+gycVouodl22XKtqK6"
    b"ai991fEMPT5E31hbzf17zX7XM7RvnWMvpVvXOffS061DdGgt7+PNe8zqsgQv0LdRihPm2zJbLbylZ+CHW2MY0QnTKT8VT53EZPbT"
    b"SUynwFvw80ZzBlehyKLiwooZMGR/xhwm8fs3cNCL9BL/ytcv6Vf8+yce8/O6m7CKXuNq98/0F/ob9H8BtPY3sg=="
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
