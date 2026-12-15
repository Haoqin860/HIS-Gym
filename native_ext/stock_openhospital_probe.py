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
        return r.contains(text) ? clipped : null;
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

CLASS_SHA = "9ef7594ed33fec883444aec8b31f04de39d7fb10e239c28118943ffe551021c3"
SOURCE_SHA = "133da1d20e47b9b63d3bc976ab3bdba1f665da9afff58fb5ac8fefe05e2cfa82"
_CODE = (
    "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"
    "ypJjir5OL3LvZT+doJMavaLoFJ3O1KeOep0PvXWttuS8qzHAIdlK7GZjG8rt/ST3TDKLHCbXsdVxNFvcalk7h+Mz1/OTFnbt"
    "jpu/3aSz5cxrqwpnm41otJMDBWtahWOcCexbmgRiLfNFV6MfEK69JEE1Opu5UE4P5UDogHE936yKIH/FfD/wwMtJ8GnuzYXc"
    "FwBP6AjoJQdA++mZzPRVvEiWlYdcJ6CNo7i1+hjmAOMod8A++QSZAS+Ay6Y1exx66BCuSuPaNKoOZnB8qcvgnmecn9+P69oZ"
    "+HTvWbhfqq5Joy40jpsainVfKI1b07g9jebS4jTCtdlGwJ1Gq9PyZFu6dxztWYCu5XaKD2PTBIw7vdlOzWG8N6dtSNvP7c0i"
    "E9FX+elGEbPok5Irw/UjrAgvv83qM1DVZf1pDIzB43qRmb13Q+g04mNYHDqFeINHZ+YSZ1Bpv49ihKtdbu3ZdgBuV707xAve"
    "n8aHqtP4SMC9rfYwHpXH49uEq2eguQX24gQjZfDOovOo0fDYSn5fSys5Q8mdIcPWT6Gg8fs5Jvu5thrmrSbLGx3ksc9vOI5l"
    "PbIL/8aqeQ9p98uO/dwzZFR6T/UfwZcb3LqbEe6noaRhuPcLFSFwBPsbPCHh/Zk0vlrD7wT/nuXf8/z7Ov++qbszQN3D3T3j"
    "eKnBq7tF9O+MyTGzXHRwQq6F8J5HmcY5+y00s3AalnErzC8eW8k/lpIrQkdK9y/ZbOcDRa+y1o6OYUH1abyyD+XcO83MlvD7"
    "+8wrm9Fp7Bwrilafwk6RJY2zznH8eIwndfdpnBujX+nuUzjX4K113b3Uva23vV7TvWn8XoNP951Bie5L44/2MbrsdTGtPzmF"
    "19kki8+gWmdz+fM0/noMCzPNvxtDIKR7dU/ZLwKaq+yNsjdqxvFPrnp/wC8k/20/Paz7AmxZ/9Fg0/1vvYSVsQ/eA7RD+v8T"
    "8B/F/8p/d+gqTdQwS591Fn6eIU3aTJmH/S5XEeNotoaG2fpsMTSq0meLpc3R5+gl41TRUKqXnqEKvbSc5qdpgb2BN6T79JJy"
    "uoI500sdznTPYbqqfm5grt3gB4xt+/Ez3Xsc3T0ytjAw9whdnabF9WWBsqeYDF7RvYGygN+dpmBDuV4uNvE0XuAGr5fetsDc"
    "ZwT3ZM5Q/VxnkUsWVegevcKWen6hqg5cGOExG5ymGue1rCGgB2x3qtADIuU8fZ5ewVKK/TRUCpEKvfIsisvpxgPwllN9QAuU"
    "6aUy5it74wA8eqVDe8FePx14e0TOnW4ZQzefO93CNulNU8MY1sr79jHcIe8V+3Czbs806Z5xWjWGoN1J05pyCrNOxzAvVK17"
    "yuk9LubenpNNqk9T2xhurD5Fbba9UbvY28l6r6teY7a8+zFf9wS05Q0+Po6a2nHq3KvRgQu/mAg0RZVYcCXewuUadrLtvy2O"
    "fo40vIbzuEXD6+dRxF6/iKfewkKNijSa87b8n9cxDXF2kvPQJTjwbwlDzuNm+8k0jokLXeDwPk+j+2z4ao2edTbJ7MDUSXo2"
    "0QmKZI/Jv2PihC57+TkeuMDx710Sc08Qs5mb827pabn0ZI6J0rsl6isgatP1omRGusCb8FzgY/UWwoDfYMsFXJahnZ2jNrYF"
    "4pUy5c6dAkr9Um1NZGG3nVjLj9PmntL+0DHqAY7QPWnaZmdhBnOd5YBJspSPB18IlVPfUTKLME4RCWjHsbrnCFlt4xTfUHuy"
    "nnORJ+AJcNgM1wY8yx2/GJHYgeXSHB1DSKLYrWm6v5weTNP77blK98v+HpervUETf6nhjMs27WGbTvN+H7L321Bbc4g+7DpB"
    "Hx2nj22u5fHH7HHPCfpUj+sQPd7Z4z5En+8cpy9sZqdue8kuMebgefoySvGs/XaSRD18pRckBWrwa/QNWznfEo2dt0/5sjdR"
    "9mvR+s0ochAgjRezz4heKvl9HC46RN/mn7TSNM6/79pptQghLKDvcbnzfTpDr0L/Pz8SUmw="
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
