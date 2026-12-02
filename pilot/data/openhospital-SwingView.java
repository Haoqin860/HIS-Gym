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
import javax.swing.JComponent;
import javax.swing.JLabel;
import javax.swing.JPasswordField;
import javax.swing.JTable;
import javax.swing.JTextField;
import javax.swing.SwingUtilities;
import javax.swing.Timer;
import javax.swing.border.TitledBorder;

// Read-only geometry for locating controls in the reference policy.
// This agent accepts no GUI commands and never serializes a password or a model object.
public class SwingView {
    public static void premain(String directory) {
        Path request = Path.of(directory, "swing.request");
        Path response = Path.of(directory, "swing.view");
        Path temporary = Path.of(directory, "swing.tmp");
        SwingUtilities.invokeLater(() -> new Timer(100, event -> {
            try {
                if (!Files.deleteIfExists(request)) return;
                StringBuilder frame = new StringBuilder();
                for (Window window : Window.getWindows()) {
                    if (window.isShowing()) visit(window, "", frame);
                }
                Files.writeString(temporary, frame, StandardCharsets.US_ASCII);
                Files.move(temporary, response, StandardCopyOption.REPLACE_EXISTING,
                        StandardCopyOption.ATOMIC_MOVE);
            } catch (java.io.IOException failure) {
                // The episode can close while handling the request.
            }
        }).start());
    }

    private static void visit(Component component, String group, StringBuilder frame) {
        if (!component.isShowing() || component.getWidth() == 0 || component.getHeight() == 0) return;
        if (component instanceof Window window) {
            group = window.getClass().getSimpleName();
            String title = window instanceof Frame f ? f.getTitle()
                    : window instanceof Dialog d ? d.getTitle() : "";
            emit(frame, group, "window", title, component.getLocationOnScreen(), component.getBounds());
        } else if (component instanceof AbstractButton button && button.isEnabled()) {
            item(frame, group, "button", button.getText(), button);
        } else if (component instanceof JLabel label) {
            item(frame, group, "label", label.getText(), label);
        } else if (component instanceof JPasswordField field) {
            item(frame, group, "password", "", field);
        } else if (component instanceof JTextField field && field.isEnabled() && field.isEditable()) {
            item(frame, group, "field", "", field);
        } else if (component instanceof JTable table) {
            for (int column = 0; column < table.getColumnCount(); column++) {
                String header = table.getColumnName(column);
                if (!(header.equalsIgnoreCase("code") || header.equalsIgnoreCase("id")
                        || header.equalsIgnoreCase("patient code"))) continue;
                Rectangle visible = table.getVisibleRect();
                for (int row = Math.max(0, table.rowAtPoint(visible.getLocation()));
                        row < table.getRowCount(); row++) {
                    Rectangle bounds = table.getCellRect(row, column, true);
                    if (bounds.y >= visible.y + visible.height) break;
                    if (!visible.contains(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2)) continue;
                    Object value = table.getValueAt(row, column);
                    if (value instanceof Number || value instanceof String) {
                        Point screen = new Point(bounds.x, bounds.y);
                        SwingUtilities.convertPointToScreen(screen, table);
                        emit(frame, group, "code", value.toString(), screen, bounds);
                    }
                }
            }
        }
        if (component instanceof JComponent swing && swing.getBorder() instanceof TitledBorder title) {
            item(frame, group, "border", title.getTitle(), swing);
        }
        if (component instanceof Container container) {
            for (Component child : container.getComponents()) visit(child, group, frame);
        }
    }

    private static void item(StringBuilder frame, String group, String kind, String text, Component component) {
        Rectangle visible = ((JComponent) component).getVisibleRect();
        if (visible.isEmpty()) return;
        Point screen = new Point(visible.x, visible.y);
        SwingUtilities.convertPointToScreen(screen, component);
        emit(frame, group, kind, text, screen, visible);
    }

    private static void emit(StringBuilder frame, String group, String kind, String text,
            Point position, Rectangle size) {
        String encoded = Base64.getEncoder().encodeToString(
                (text == null ? "" : text).getBytes(StandardCharsets.UTF_8));
        frame.append(group).append('\t').append(kind).append('\t').append(encoded).append('\t')
                .append(position.x).append('\t').append(position.y).append('\t')
                .append(size.width).append('\t').append(size.height).append('\n');
    }
}
