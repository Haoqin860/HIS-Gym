"""Read-only observer of visible stock rows, clipped exactly by Swing.

Build the included source using javac --release 17 -g:none StockCells.java.
The private session uses the same wire format as the clinic observer. Only
the stock browser of the currently active window is eligible.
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
import javax.swing.table.JTableHeader;

public final class StockCells {
    public static void premain(String dir) {
        Path path = Path.of(dir);
        SwingUtilities.invokeLater(() -> new Timer(100, e -> {
            try {
                if (!Files.deleteIfExists(path.resolve("opd.request"))) return;
                StringBuilder out = new StringBuilder();
                for (Window w : Window.getWindows()) {
                    if (!w.isShowing()) continue;
                    if (!w.isActive() || !w.getClass().getName().equals("org.isf.medicalstock.gui.MovStockBrowser")) continue;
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

    static String painted(JLabel l, Rectangle cell) {
        String value=l.getText();
        if (value==null || value.startsWith("<html>")) return null;
        Insets i=l.getInsets();
        Rectangle r=new Rectangle(i.left,i.top,cell.width-i.left-i.right,cell.height-i.top-i.bottom);
        if (r.width<1 || r.height<1) return null;
        Rectangle text=new Rectangle();
        String clipped=SwingUtilities.layoutCompoundLabel(l, l.getFontMetrics(l.getFont()), value,
            l.getIcon(), l.getVerticalAlignment(), l.getHorizontalAlignment(), l.getVerticalTextPosition(),
            l.getHorizontalTextPosition(), r, new Rectangle(), text, l.getIconTextGap());
        if(clipped==null || clipped.isEmpty())return null;
        // Swing can crop the line leading without cropping the glyphs.
        if(!clipped.matches("[ -~]+"))return null;
        FontMetrics metrics=l.getFontMetrics(l.getFont());
        var frc=metrics.getFontRenderContext();
        Rectangle ink=l.getFont().createGlyphVector(frc,clipped).getPixelBounds(
              frc,text.x,text.y+metrics.getAscent());
        Rectangle bounds=new Rectangle(0,0,cell.width,cell.height);
        return text.x>=0 && text.x+metrics.stringWidth(clipped)<=cell.width
            && bounds.contains(ink) ? clipped : null;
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
                // Only a visible scrollbar or a partially clipped row can signal
                // that this is not a complete stock list. Never export hidden row counts.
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
                    if (!(caption instanceof JLabel label)) continue;
                    String title=painted(label,head);
                    if(col==0)send(w,h,head,"label",id,0,"table","",out);
                    if (title==null || !title.matches("(?i)(REF.*|DATE|TYPE|QTY|PHARM.*)")) continue;
                    send(w,h,head,"label",id,0,title,"",out);
                    for (int y=visible.y; y<visible.y+visible.height;) {
                        int row=t.rowAtPoint(new Point(visible.x,y));
                        if (row<0) break;
                        Rectangle full=t.getCellRect(row,col,true);
                        if (full.height<1 || full.y+full.height<=y) break;
                        y=full.y+full.height;
                        Rectangle rect=t.getCellRect(row,col,false);
                        if (!visible.contains(rect)) {
                            send(w,t,visible,"scroll",id,0,"","",out);
                            continue;
                        }
                        Component shown=t.prepareRenderer(t.getCellRenderer(row,col),row,col);
                        String value=shown instanceof JLabel l ? painted(l,rect) : null;
                        send(w,t,rect,value==null ? "blocked" : "cell",id,row,title,value==null ? "" : value,out);
                    }
                }
                return;
            }
            if (widget instanceof JTextField f && f.isEditable() && f.isEnabled()
                && f.getScrollOffset()==0 && fits(f,f.getText(),visible)
                && f.getText().strip().matches("[0-9]{2}/[0-9]{2}/[0-9]{4}"))
                send(w,c,visible,"field",0,0,"",f.getText(),out);
        }
        if (c instanceof Container container)
            for (Component child : container.getComponents()) visit(w,child,out,tables);
    }
}
"""

CLASS_SHA = "209787e4f54f91d6629855e0a429b53792b91653179e7879ac9f1fef823d7f4c"
SOURCE_SHA = "f0016354e84e7cb9ba48e04dce55c3f31793c0df3df04eeac5abb5ad2ddde0da"
_CODE = (
    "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"
    "HsaxJne945qlzs0DXY2Wcn9p8ugesaonjX/bzdQVr0kM/OdhvMaxU3oUS0Xnv6ZxfBznZJonxjG/RnfrLh+V+DWHj5z8v26C"
    "3I5Gr9/LXMm7hx7WPX5vmmY1CWuaq5ex5XbDvY9ul+8Kv/dJqpI/mekqTac1zdJnPQ+vjJwtbWbO3ec6HCVCV62habY+W4KC"
    "1uizJSrm6HP0sglqaCr3e3eLNB69zEcXWNJclJFGLz9Kul7uo4stkPDSZTl0MmCTCSoa5/rn2vDgR2jzHryiuw+hb4MFA//c"
    "g3RJmi5trPBXPMh88Jzu9rMGzjStaPLpPoH2Q4xYn8yXr83+uXuF7oGcrsa59iSHTKrUXXqlZZCFRQ2570SSuy36NK20X2ua"
    "/LrfSgyVul9sME+fp1eyDQSKTVXCp1Kveh6lPurYB7eP1vk1f4VenunjRODSq2zmVbd5ad+b/YIM6h5HPyODuiW80rR+HGvk"
    "fdU4Vsi7bzfeoVsjbIsJ2jiOausjTe/yEae6Q4KFWtEg7BAFrEFZpfYIGeO4sPYwGRYkaatA8tlGBonGgrn3YL7u8mvLOVJ1"
    "T139BG27TaN9J/48mTRL5mHhGXgDp2nYxtHxpiStY6ThVRxHs4bXjqOEM9jZPPQGFml0ukY1b2KVhpesQNMqjmOBZDr+LWGa"
    "42iynszkJQmzE7xXzdPoLot+pUZfs1fJLMHsSb4srpMsibJx+5IEqsOafow7TnAyf5vMnJPMLOHK3y4/LZefjDFTertMPQVM"
    "Lb5uTm4z8QVeh+sE+9VdSAb8DQMnsDDDOztGXDQfIZ4pQ87cIaDcK6XjZEnhtKoE3yEyN5QP1jxF1wMHaTRNO6ySgom5aMzs"
    "brLlerjz0Rof3fgk3VTCB8tbJekdwsoNB+mOzgm6c139s428sbr8Lj+n1mC937Xcjox7JIVguTTvHUeNJE9OCvf56GNp+rg1"
    "VuV82sv7SRfvQTyjjssHBrWLQZ3m9R6w1ltXX7efPul4hj4zQXv667n/c1a/6xl6ZINjPz3as8G5nx7vmaCv9HNcdz5h1Utz"
    "8AgdZEw8bL3tLacRnvITsp9r8Gr0vGWcb4vFjlteXvg6Kv4qVr8YJTYFSOPJHDTf4dlV/P4pHPQifZd/0voB/Yh/v7JqhBLU"
    "cPD8mmu339Ar9Hvofwf5wQ3E"
)


def install(session: Path):
    bytecode = zlib.decompress(base64.b64decode(_CODE, validate=True))
    if (
        hashlib.sha256(SOURCE.encode()).hexdigest() != SOURCE_SHA
        or hashlib.sha256(bytecode).hexdigest() != CLASS_SHA
        or bytecode[:8] != b"\xca\xfe\xba\xbe\x00\x00\x00="
    ):
        raise EpisodeError("stock_observer_pin")
    output = session / "stock-cells.jar"
    with zipfile.ZipFile(output, "x") as archive:
        for name, payload in (
            ("META-INF/MANIFEST.MF", b"Manifest-Version: 1.0\r\nPremain-Class: StockCells\r\n\r\n"),
            ("StockCells.class", bytecode),
        ):
            archive.writestr(zipfile.ZipInfo(name), payload)
    output.chmod(0o600)
    return output
