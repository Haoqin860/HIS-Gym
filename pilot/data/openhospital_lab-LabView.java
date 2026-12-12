import java.awt.Component;
import java.awt.Container;
import java.awt.Dialog;
import java.awt.Frame;
import java.awt.Point;
import java.awt.Rectangle;
import java.awt.Window;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.Base64;
import javax.swing.AbstractButton;
import javax.swing.JComboBox;
import javax.swing.JComponent;
import javax.swing.JList;
import javax.swing.JPasswordField;
import javax.swing.JTable;
import javax.swing.JTextField;
import javax.swing.SwingUtilities;
import javax.swing.Timer;
import javax.swing.plaf.basic.ComboPopup;

// The trusted reference may locate visible controls only. No callbacks to the HIS,
// off-screen rows, patient text, credentials or synthetic input from the probe.
public final class LabView {
    public static void premain(String directory) {
        Path root = Path.of(directory);
        SwingUtilities.invokeLater(() -> new Timer(80, tick -> {
            try {
                if (!Files.deleteIfExists(root.resolve("swing.request"))) return;
                StringBuilder output = new StringBuilder();
                for (Window w : Window.getWindows()) {
                    if (!w.isShowing()) continue;
                    String group = w.getClass().getSimpleName();
                    String title = w instanceof Dialog d ? d.getTitle() : w instanceof Frame f ? f.getTitle() : "";
                    emit(output, group, "window", title, new Point(0,0), w.getBounds());
                    visit(w, group, w, output);
                }
                Path tmp = root.resolve("swing.tmp");
                Files.writeString(tmp, output, StandardCharsets.US_ASCII);
                Files.move(tmp, root.resolve("swing.view"), StandardCopyOption.ATOMIC_MOVE,
                           StandardCopyOption.REPLACE_EXISTING);
            } catch (java.io.IOException closing) {
                // Session teardown can coincide with the final read.
            }
        }).start());
    }

    static void visit(Window w, String group, Component c, StringBuilder output) {
        if (!c.isShowing() || c.getWidth() == 0 || c.getHeight() == 0) return;
        if (c instanceof JComponent jc && jc.isEnabled() && !jc.getVisibleRect().isEmpty()) {
            Rectangle b = jc.getVisibleRect();
            Point pt = position(w, group, jc, b);
            if (jc instanceof AbstractButton button) {
                emit(output, group, "button", button.getText(), pt, b);
            } else if (jc instanceof JPasswordField) {
                emit(output, group, "password", "", pt, b);
            } else if (jc instanceof JTextField field && field.isEditable()) {
                // The only editable text fields on LabNew are the date and time.
                String value = group.equals("LabNew") ? field.getText() : "";
                emit(output, group, "field", value, pt, b);
            } else if (jc instanceof JTable table) {
                boolean picker = group.equals("JDialog") || group.equals("SelectPatient");
                if ((picker || group.equals("LabNew")) && table.getColumnCount() > 0) {
                    for (int i = Math.max(0, table.rowAtPoint(b.getLocation())); i < table.getRowCount(); i++) {
                        Rectangle cell = table.getCellRect(i, 0, true);
                        if (cell.y >= b.y+b.height) break;
                        if (!b.contains(cell.getCenterX(), cell.getCenterY())) continue;
                        Object value = table.getValueAt(i, 0);
                        if (!(value instanceof String || value instanceof Number)) continue;
                        String kind = picker ? (table.isRowSelected(i) ? "selected" : "code") : "exam";
                        emit(output, group, kind, value.toString(), position(w, group, table, cell), cell);
                    }
                }
            } else if (jc instanceof JComboBox<?> combo && group.equals("LabNew")) {
                Object selection = combo.getSelectedItem();
                emit(output, group, "combo", selection instanceof String s ? s : "", pt, b);
                if (combo.isPopupVisible() && combo.getUI().getAccessibleChild(combo, 0) instanceof ComboPopup menu) {
                    JList<?> list = menu.getList();
                    if (list.isShowing()) {
                        for (int i = Math.max(0, list.getFirstVisibleIndex()); i <= list.getLastVisibleIndex(); i++) {
                            Rectangle cell = list.getCellBounds(i, i);
                            if (cell == null || !list.getVisibleRect().contains(cell.getCenterX(), cell.getCenterY())) continue;
                            Object value = list.getModel().getElementAt(i);
                            if (value instanceof String s) {
                                Point p = cell.getLocation();
                                SwingUtilities.convertPointToScreen(p, list);
                                emit(output, group, "option", s, p, cell);
                            }
                        }
                    }
                }
            }
        }
        if (c instanceof Container parent)
            for (Component child : parent.getComponents()) visit(w, group, child, output);
    }

    static Point position(Window w, String group, JComponent c, Rectangle bounds) {
        Point p = bounds.getLocation();
        if (group.equals("LabNew") || group.equals("JDialog") || group.equals("SelectPatient")
                || group.equals("LabBrowser")) return SwingUtilities.convertPoint(c,p,w);
        SwingUtilities.convertPointToScreen(p,c);
        return p;
    }

    static void emit(StringBuilder out, String group, String kind, String value, Point p, Rectangle b) {
        String encoded = Base64.getEncoder().encodeToString(
                (value == null ? "" : value).getBytes(StandardCharsets.UTF_8));
        out.append(group).append('\t').append(kind).append('\t').append(encoded).append('\t')
           .append(p.x).append('\t').append(p.y).append('\t').append(b.width).append('\t').append(b.height).append('\n');
    }
}
