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
            if (widget instanceof JTextField f && !(f instanceof JPasswordField)
                && f.isEditable() && f.isEnabled()) {
                boolean picker=false;
                for(Container a=f.getParent();a!=null&&a!=w;a=a.getParent())
                    if (a.getClass().getName().equals("com.github.lgooddatepicker.components.DatePicker"))
                        picker=true;
                String value=f.getText();
                boolean full=f.getScrollOffset()==0 && fits(f,value,visible);
                if(full && value.matches("[0-9]{2}/[0-9]{2}/[0-9]{4}"))
                    send(w,c,visible,"field",0,0,"",value,out);
                else if(picker) {
                    String label=!full?"clipped":value.isEmpty()?"blank":"partial";
                    send(w,c,visible,"filter",0,0,label,"",out);
                }
            }
        }
        if (c instanceof Container container)
            for (Component child : container.getComponents()) visit(w,child,out,tables);
    }
}
"""

CLASS_SHA = "f4858295f81313d4ecbf0a5da344437ad33bcf7b60adb8cad6b929651a441da2"
SOURCE_SHA = "045373bc1cff7032e8477edd90748c00fc6a77110124bd8e5bc1ffb79d9fb050"
_CODE = (
    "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"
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
