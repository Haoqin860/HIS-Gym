"""Read only the fully displayed synthetic tax credential in the active editor.

Build with javac --release 17 -g:none TaxField.java. This observer never
accepts actions, direct record identifiers or business data as input.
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

public final class TaxField {
    public static void premain(String dir) {
        Path path = Path.of(dir);
        SwingUtilities.invokeLater(() -> new Timer(100, e -> {
            try {
                if (!Files.deleteIfExists(path.resolve("credential.request"))) return;
                StringBuilder out = new StringBuilder();
                for (Window w : Window.getWindows()) {
                    if (!w.isShowing()) continue;
                    if (!w.isActive() || !w.getClass().getName().equals("org.isf.patient.gui.PatientInsertExtended")) continue;
                    visit(w, w, out);
                }
                Path tmp = path.resolve("credential.pending");
                Files.writeString(tmp, out, StandardCharsets.US_ASCII);
                Files.move(tmp, path.resolve("credential.response"), StandardCopyOption.ATOMIC_MOVE,
                           StandardCopyOption.REPLACE_EXISTING);
            } catch (Exception ignored) { /* Closing or unstable frame, no partial response. */ }
        }).start());
    }

    static boolean visible(Window w, JComponent c, String text) {
        if (!c.isShowing() || text==null || text.startsWith("<html>")) return false;
        Rectangle r=c.getVisibleRect();
        if(r.width<=0 || r.height<=0 || r.x!=0 || r.y!=0) return false;
        Insets b=c.getInsets();
        int width=c.getFontMetrics(c.getFont()).stringWidth(text);
        if(width<=0 || width+b.left+b.right>r.width) return false;
        for (int x : new int[]{b.left+1, b.left+width/2, b.left+width-1}) {
            Point pos=SwingUtilities.convertPoint(c,x,r.height/2,w);
            Component onTop=SwingUtilities.getDeepestComponentAt(w,pos.x,pos.y);
            if (onTop==null || !(onTop==c || SwingUtilities.isDescendingFrom(onTop,c))) return false;
        }
        return true;
    }

    static void visit(Window w, Component c, StringBuilder out) {
        if(!c.isShowing()) return;
        if(c instanceof JLabel label && label.getText()!=null && "Tax Number ID".equals(label.getText().strip()) &&
           visible(w,label,label.getText())) {
            Container row=label.getParent().getParent();
            if (!(row.getLayout() instanceof BorderLayout layout)) return;
            Component side=layout.getLayoutComponent(BorderLayout.EAST);
            if(!(side instanceof Container panel)) return;
            for(Component f:panel.getComponents()) {
                if (f instanceof JTextField field && !(f instanceof JPasswordField) &&
                    field.isEnabled() && field.getScrollOffset()==0 &&
                    visible(w,field,field.getText()) && field.getText().matches("TX[0-9]{7}"))
                    out.append(field.getText()).append("\n");
            }
        }
        if(c instanceof Container panel)
            for(Component f:panel.getComponents()) visit(w,f,out);
    }
}
"""

CLASS_SHA = "d9b36a70b0714bb6ebfb583ee8bef92d285c8da4331f78feffb16cd4f4532afa"
SOURCE_SHA = "2aae60c01a4f137bdc8d6dbbe94ce47e68734b9c00ae688a80fdec860ae90dcb"
_CODE = (
    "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"
    "wwp2PrsAwecBDYGp5A=="
)


def install(session: Path):
    bytecode = zlib.decompress(base64.b64decode(_CODE, validate=True))
    if (
        hashlib.sha256(SOURCE.encode()).hexdigest() != SOURCE_SHA
        or hashlib.sha256(bytecode).hexdigest() != CLASS_SHA
        or bytecode[:8] != b"\xca\xfe\xba\xbe\x00\x00\x00="
    ):
        raise EpisodeError("intake_observer_pin")
    output = session / "intake-field.jar"
    with zipfile.ZipFile(output, "x") as archive:
        for name, payload in (
            ("META-INF/MANIFEST.MF", b"Manifest-Version: 1.0\r\nPremain-Class: TaxField\r\n\r\n"),
            ("TaxField.class", bytecode),
        ):
            archive.writestr(zipfile.ZipInfo(name), payload)
    output.chmod(0o600)
    return output
