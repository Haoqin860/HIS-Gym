"""Read only visible labels, fields, toggles and buttons in the active synthetic editor.

Build with javac --release 17 -g:none ObservationPanel.java.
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
import javax.swing.text.JTextComponent;

public final class ObservationPanel {
    public static void premain(String dir) {
        Path path = Path.of(dir);
        SwingUtilities.invokeLater(() -> new Timer(100, e -> {
            try {
                if (!Files.deleteIfExists(path.resolve("measurement.request"))) return;
                StringBuilder out = new StringBuilder();
                for (Window w : Window.getWindows()) {
                    if (!w.isShowing() || !w.isActive()) continue;
                    if (!w.getClass().getName().equals("org.isf.examination.gui.PatientExaminationEdit")) continue;
                    visit(w, w, out);
                }
                Path tmp = path.resolve("measurement.pending");
                Files.writeString(tmp, out, StandardCharsets.US_ASCII);
                Files.move(tmp, path.resolve("measurement.response"), StandardCopyOption.ATOMIC_MOVE,
                           StandardCopyOption.REPLACE_EXISTING);
            } catch (Exception ignored) { /* Retry the active visible dialog only, never a partial response. */ }
        }).start());
    }

    static void emit(Window w, JComponent c, StringBuilder out, String kind, String value, boolean selected) {
        Rectangle r=c.getVisibleRect();
        if (r.width<=0 || r.height<=0 || r.x!=0 || r.y!=0 || value==null || value.startsWith("<html>")) return;
        Insets b=c.getInsets();
        FontMetrics metrics=c.getFontMetrics(c.getFont());
        int width=metrics.stringWidth(value);
        if (width+b.left+b.right>r.width || value.contains("\n") || (!value.isEmpty() && metrics.getHeight()>r.height)) return;
        if (c instanceof JTextField f && f.getScrollOffset()!=0) return;
        Point center=SwingUtilities.convertPoint(c, r.width/2,r.height/2,w);
        for (int x : new int[]{1,r.width/2,r.width-2}) {
            Point pos=SwingUtilities.convertPoint(c,x,r.height/2,w);
            Component onTop=SwingUtilities.getDeepestComponentAt(w,pos.x,pos.y);
            if (onTop==null || !(onTop==c || SwingUtilities.isDescendingFrom(onTop,c))) return;
        }
        boolean edit=c.isEnabled() && (!(c instanceof JTextComponent t) || t.isEditable());
        String text=Base64.getEncoder().encodeToString(value.getBytes(StandardCharsets.UTF_8));
        out.append(kind).append(' ').append(center.x).append(' ').append(center.y).append(' ')
            .append(edit ? '1' : '0').append(' ').append(selected ? '1' : '0').append(' ')
            .append(text.isEmpty() ? "-" : text).append('\n');
    }

    static void visit(Window w, Component c, StringBuilder out) {
        if (!c.isShowing() || c instanceof JPasswordField || c instanceof JTable || c instanceof JComboBox) return;
        if (c instanceof JLabel l) emit(w,l,out,"label",l.getText(),false);
        else if (c instanceof JTextField f) emit(w,f,out,"field",f.getText(),false);
        else if (c instanceof JTextArea a) emit(w,a,out,"area",a.getText(),false);
        else if (c instanceof JCheckBox b) emit(w,b,out,"box","",b.isSelected());
        else if (c instanceof JButton b) emit(w,b,out,"button",b.getText(),false);
        else if (c instanceof Container parent) {
            for (Component child:parent.getComponents()) visit(w,child,out);
        }
    }
}
"""

CLASS_SHA = "d6d274a3452b9a8c8564e241aeef8001cc865f847b924d15e69fcd6e6b6a8535"
SOURCE_SHA = "eb74152e9564c842de843dab064555d968de4e396361a4406af96b41811786a0"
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
        raise EpisodeError("measurement_observer_pin")
    output = session / "measurement-field.jar"
    with zipfile.ZipFile(output, "x") as archive:
        for name, payload in (
            ("META-INF/MANIFEST.MF", b"Manifest-Version: 1.0\r\nPremain-Class: ObservationPanel\r\n\r\n"),
            ("ObservationPanel.class", bytecode),
        ):
            archive.writestr(zipfile.ZipInfo(name), payload)
    output.chmod(0o600)
    return output
