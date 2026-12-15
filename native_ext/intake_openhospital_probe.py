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
                    if (!w.getClass().getName().equals("org.isf.patient.gui.PatientInsertExtended")) continue;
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
        if(c instanceof JLabel label && label.getText()!=null && "Tax Number ID".equals(label.getText().strip())) {
            if(!visible(w,label,label.getText())) {
                out.append("label\n");
                return;
            }
            if(!w.isActive()) {
                // Only the visible static label. No document contents from an inactive window.
                Point p=SwingUtilities.convertPoint(label,label.getWidth()/2,label.getHeight()/2,w);
                out.append("focus ").append(p.x).append(' ').append(p.y).append('\n');
                return;
            }
            Container row=label.getParent().getParent();
            if (!(row.getLayout() instanceof BorderLayout layout)) { out.append("row\n"); return; }
            Component side=layout.getLayoutComponent(BorderLayout.EAST);
            if(!(side instanceof Container panel)) { out.append("column\n"); return; }
            int count=0;
            for(Component f:panel.getComponents()) {
                if (f instanceof JTextField field && !(f instanceof JPasswordField)) {
                    count++;
                    if (!field.isEnabled()) out.append("disabled");
                    else if (field.getScrollOffset()!=0) out.append("offset");
                    else if (!field.isShowing()) out.append("hidden");
                    else if (field.getText().isEmpty()) out.append("empty");
                    else if (!visible(w,field,field.getText())) {
                        Rectangle r=field.getVisibleRect();
                        Insets b=field.getInsets();
                        int width=field.getFontMetrics(field.getFont()).stringWidth(field.getText());
                        if(r.width<=0 || r.height<=0 || r.x!=0 || r.y!=0) out.append("clipped");
                        else if(width<=0 || width+b.left+b.right>r.width) out.append("narrow");
                        else out.append("occluded");
                    }
                    else if (!field.getText().matches("TX[0-9]{7}")) out.append("format");
                    else out.append(field.getText());
                    out.append('\n');
                }
            }
            if(count==0) out.append("absent\n");
        }
        if(c instanceof Container panel)
            for(Component f:panel.getComponents()) visit(w,f,out);
    }
}
"""

CLASS_SHA = "6a8c4dd8b18ec34ed9ef4ce4f83095631e90b65ea2d0966f27baa048c084e079"
SOURCE_SHA = "a99746700539d6d296233a2c79089f71b03daa9ef0e3615b907135b03469941f"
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
