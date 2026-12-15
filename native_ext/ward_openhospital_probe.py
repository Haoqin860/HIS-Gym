"""Passive reference-only Swing table observer. Rebuild with JDK 21
javac --release 17 -proc:none -g:none WardCells.java. The portable JRE
requires only the embedded, hash-checked Java 17 class.
"""

import base64
import zipfile
import zlib
from hashlib import sha256
from pathlib import Path

from pilot.runner import EpisodeError

SOURCE = r"""
import java.awt.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.Base64;
import java.util.regex.*;
import javax.swing.*;
import javax.swing.table.*;

public final class WardCells {
    public static void premain(String directory) {
        Path root = Path.of(directory);
        SwingUtilities.invokeLater(() -> new Timer(85, event -> {
            try {
                if (!Files.deleteIfExists(root.resolve("ward.request"))) return;
                StringBuilder packet = new StringBuilder();
                for (Window w : Window.getWindows()) {
                    String name = w.getClass().getSimpleName();
                    if (!w.isShowing() || !w.isActive() ||
                        !name.matches("AdmittedPatientBrowser|Admission(s?Browser|History|List|HistoryBrowser)|Patient(History|AdmissionHistory|Admissions)")) continue;
                    walk(w, w, new int[2], packet);
                }
                Path temp = root.resolve("ward.tmp");
                Files.writeString(temp, packet, StandardCharsets.US_ASCII);
                Files.move(temp, root.resolve("ward.response"),
                    StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
            } catch (Exception closing) { /* No packet for an unstable frame. */ }
        }).start());
    }

    static void marker(Window w, JComponent c, Rectangle box, String kind, String flag,
                       int table, int row, StringBuilder packet) {
        if (box == null || box.isEmpty() || !c.getVisibleRect().contains(box)) return;
        Point p = SwingUtilities.convertPoint(c,box.x+box.width/2,box.y+box.height/2,w);
        if (!w.contains(p)) return;
        packet.append(w.getClass().getSimpleName()).append('\t').append(table).append('\t')
              .append(row).append('\t').append(b64(kind)).append('\t').append(b64(flag))
              .append('\t').append(p.x).append('\t').append(p.y).append('\n');
    }

    static boolean history(String title) {
        return title != null && title.strip().toLowerCase(java.util.Locale.ROOT)
            .matches("((patient|admission|admissions|patient admission) )?history|admissions|admission list|past admissions|previous admissions|hospitalizations");
    }

    // Strict, labelled entries in read-only plain text. Never transmit the
    // body, an unrecognised line, a generic number, or a clipped substring.
    static final Pattern ITEM = Pattern.compile(
        "(?i)\\G[ \\t,;|]*(?:(admission (?:no\\.?|number|id|code)|adm\\.? no\\.?|patient (?:code|id))\\s*[:#]\\s*([0-9]+)"
        + "|((?:current |admission )?ward)\\s*:\\s*([a-z0-9_-]{1,12})"
        + "|(admission date|date of admission|discharge date|date of discharge)\\s*:\\s*"
        + "([0-9]{2,4}[-/][0-9]{2}[-/][0-9]{2,4}(?: [0-9]{2}:[0-9]{2}(?::[0-9]{2})?)?)"
        + "|(status)\\s*:\\s*(admitted|discharged|inpatient))(?=$|[ \\t,;|])");
    static void entries(Window w, JComponent c, String body, int[] next, StringBuilder out) {
        if (body == null || body.isBlank() || body.length()>4096) return;
        StringBuilder fields = new StringBuilder();
        int row=-1;
        Rectangle box=c.getVisibleRect();
        for (String line : body.strip().split("\\R")) {
            String s=line.strip();
            if (s.isBlank() || history(s)) continue;
            Matcher match=ITEM.matcher(s);
            int end=0;
            while (match.find()) {
                int k=1;
                while (match.group(k)==null) k+=2;
                String key=match.group(k).toLowerCase(java.util.Locale.ROOT);
                if (k==1 && !key.startsWith("patient")) row++;
                if (row<0) return;
                marker(w,c,box,"history:"+key,match.group(k+1),1000+next[1],row,fields);
                end=match.end();
            }
            if (end!=s.length()) return;
        }
        if (row>=0) {
            next[1]++;
            out.append(fields);
        }
    }

    static void walk(Window w, Component c, int[] next, StringBuilder packet) {
        if (!c.isShowing() || c.getWidth() < 1 || c.getHeight() < 1) return;
        if (c instanceof JTextArea a && !a.isEditable()) {
            Rectangle v=a.getVisibleRect();
            marker(w,a,v,"panel","text",0,0,packet);
            if (v.contains(0,0,a.getWidth(),a.getHeight()) && !a.getLineWrap()
                && a.getPreferredSize().width<=a.getWidth() && a.getPreferredSize().height<=a.getHeight())
                entries(w,a,a.getText(),next,packet);
            else marker(w,a,v,"layout","clip",0,0,packet);
            return;
        }
        if (c instanceof JLabel l && !(c.getParent() instanceof CellRendererPane)) {
            Rectangle v=l.getVisibleRect();
            if (v.contains(0,0,l.getWidth(),l.getHeight())) {
                String value=text(l,v);
                if (value!=null && value.contains(":")) entries(w,l,value,next,packet);
            }
        }
        if (c instanceof JEditorPane e && !e.isEditable())
            marker(w,e,e.getVisibleRect(),"panel","rich",0,0,packet);
        if (c instanceof JList<?> list)
            marker(w,list,list.getVisibleRect(),"panel","list",0,0,packet);
        if (c instanceof JComboBox<?> box)
            marker(w,box,box.getVisibleRect(),"panel","combo",0,0,packet);
        if (c instanceof JComponent jc && jc.getBorder() instanceof javax.swing.border.TitledBorder tb
            && history(tb.getTitle())) marker(w,jc,jc.getVisibleRect(),"panel","history",0,0,packet);
        if (c instanceof JTabbedPane tabs) {
            for (int n=0; n<tabs.getTabCount(); n++) {
                Rectangle box=tabs.getBoundsAt(n);
                String label=tabs.getTitleAt(n);
                if (box == null || label == null || tabs.getTabComponentAt(n)!=null ||
                    tabs.getIconAt(n)!=null || tabs.getFontMetrics(tabs.getFont()).stringWidth(label)>box.width)
                    continue;
                String flag=!history(label) ? "other" : !tabs.isEnabledAt(n) || !tabs.isEnabled() ?
                    "disabled" : tabs.getSelectedIndex()==n ? "active" : "history";
                marker(w,tabs,box,"tab",flag,0,0,packet);
            }
        }
        if (c instanceof AbstractButton b && !b.isEnabled() && history(b.getText()))
            marker(w,b,b.getVisibleRect(),"disabled","history",0,0,packet);
        if (c instanceof JTable t) {
            int id = ++next[0];
            JTableHeader header = t.getTableHeader();
            if (header == null || !header.isShowing() || t.isEditing()) return;
            Rectangle viewport = t.getVisibleRect();
            if (viewport.isEmpty()) return;
            if (viewport.width<t.getWidth()) marker(w,t,viewport,"layout","horizontal",0,0,packet);
            if (viewport.height<t.getHeight()) marker(w,t,viewport,"layout","vertical",0,0,packet);
            for (int j = 0; j < t.getColumnCount(); j++) {
                Rectangle top = header.getHeaderRect(j);
                if (!header.getVisibleRect().contains(top)) continue;
                TableColumn col = header.getColumnModel().getColumn(j);
                TableCellRenderer r = col.getHeaderRenderer();
                if (r == null) r = header.getDefaultRenderer();
                String label = text(r.getTableCellRendererComponent(t,col.getHeaderValue(),false,false,-1,j),top);
                if (label == null) {
                    marker(w,header,top,"layout","clip",0,0,packet);
                    continue;
                }
                String heading = label.toLowerCase(java.util.Locale.ROOT).replaceAll("[^a-z]", "");
                boolean name = w.getClass().getSimpleName().equals("AdmittedPatientBrowser")
                    && heading.matches("name|patient|patientname|fullname|surname|secondname|lastname|familyname");
                if (!name && !heading.matches(".*(code|id|no|number|ward|adm|disch|date|status|prog|inpatient|ipn|registration|hospitalization).*"))
                    continue;
                for (int i = Math.max(0,t.rowAtPoint(viewport.getLocation())); i < t.getRowCount(); i++) {
                    Rectangle cell = t.getCellRect(i,j,false);
                    if (cell.y >= viewport.y + viewport.height) break;
                    if (!viewport.contains(cell)) continue;
                    Component rendered = t.prepareRenderer(t.getCellRenderer(i,j),i,j);
                    if (t.isCellSelected(i,j) && rendered instanceof JComponent rc && rc.isOpaque()
                        && !t.getBackground().equals(t.getSelectionBackground())
                        && t.getSelectionBackground().equals(rc.getBackground()))
                        marker(w,t,cell,"selected","highlight",id,i,packet);
                    String value = text(rendered,cell);
                    if (rendered instanceof JCheckBox cb && heading.matches("admitted|inpatient")
                        && cb.getPreferredSize().width<=cell.width && cb.getPreferredSize().height<=cell.height)
                        value=cb.isSelected() ? "yes" : "no";
                    if (value == null) {
                        marker(w,t,cell,"layout","clip",0,0,packet);
                        continue;
                    }
                    // Match the common synthetic search term ONLY in fully rendered name cells.
                    // No name or truncated text enters the packet.
                    if (name) value = value.matches("(?i).*\\bCensustest\\b.*") ? "match" : "other";
                    Point p = SwingUtilities.convertPoint(t,cell.x+cell.width/2,cell.y+cell.height/2,w);
                    packet.append(w.getClass().getSimpleName()).append('\t').append(id).append('\t')
                          .append(i).append('\t').append(b64(name ? "scope" : label)).append('\t').append(b64(value))
                          .append('\t').append(p.x).append('\t').append(p.y).append('\n');
                }
            }
        } else if (c instanceof Container parent) {
            for (Component child : parent.getComponents()) walk(w,child,next,packet);
        }
    }

    static String text(Component component, Rectangle box) {
        if (!(component instanceof JLabel l) || l.getText() == null) return null;
        String s = l.getText();
        if (s.stripLeading().startsWith("<")) return null;
        FontMetrics metrics = l.getFontMetrics(l.getFont());
        Insets in = l.getInsets();
        Icon icon = l.getIcon();
        if (icon != null && (s.isEmpty() || l.getHorizontalTextPosition() == SwingConstants.CENTER)) return null;
        int extra = icon == null ? 0 : icon.getIconWidth() + l.getIconTextGap();
        return metrics.stringWidth(s) + in.left + in.right + extra <= box.width
            && metrics.getHeight() <= box.height ? s : null;
    }

    static String b64(String s) {
        return Base64.getEncoder().encodeToString(s.getBytes(StandardCharsets.UTF_8));
    }
}
"""

CLASS_SHA = "7175a3e4b0660b1fc3be87aac03018ac8cc05a6d6b52f5f59671d2a6b52bbae9"
SOURCE_SHA = "7263e61de1bf327c685d44a7bb889c96a4cc27939eca39614e56139f9b9690d4"
_CODE = (
    b"eNq1Ogl0U9exM1fLk+TrTUKQBwTMEpA39jiJzGY7JojY4GIDAUPg2X5gBVlSJBlD4jQb/U3TNt3b2G3aBNL6t03TsFRxyPKTLtCm"
    b"dO9v6b6v6ZamzW8SiP/Me0+ybMuE33M+id67d2bu3Llz585yn59//dQzALBK3OsBATYF7BIc4EQouUk7oC2OaNF9izd13KR3phCc"
    b"K8PRcGo1gi1QvlUB1xii1lQiHN1XAB4oUEBKKIQiBK+Bj4Zji/eGI/riFi3VjSBiexFqA03jx9a2TwSVN03kUOslgUsklIKXREn0"
    b"RhEqAvnoynP4be6NRrWOiF7rgSngV2CqhGlwGcJ0Jjm4ONkX5kn5uSUVjoRTYT2JUBCOHojt15u0lJ5AmBbIx698qwemwwwFZkq4"
    b"HGZl1qz1pRZvJq0RbURHUMLJxp546pChux0eKIM5CsyVMA/mI0zNlWFDQ6wnHovqUVJ40T49tTWcDNM8m40dmBqw1jSGfS1LsEDC"
    b"QggguDpj0ZQWjiZHBR5LXL7DTeQVEiqhCgEP0i/EkEUSFjPE0RfuSnUzZKmEZQbNIe6tkHAl95zdenhfd4r1eJWEq+EaBElzHtAT"
    b"qZZYmMVemTNvdjW1oVA+aM56jNG0llpYqcAqXg6ZWnEWvS0c7Yr1IfgC44ewQgWslVAH9aQAUlpDREsmmTTXBAwg8b8WGhVYJ+E6"
    b"WJ/hP4pHKKTxreGeeETfqPXQ1k0Zw8SySw9sgOsVaJLQDBtJ0+MJ6nvDkS42GqcWj+vRLoTqwKTWPXGcwb+Fmb8JYWag4eKErUzY"
    b"xoShixFuhW0K3CBhO+xAcG/TEl0NeiRCK7Z11KxAWHBJAta6YSdUKLCLrHPsNjBiqQcU2CNBY9U6kjQi7oZO6FJAl7AX9mU8Ri+d"
    b"scVNsU6Nz4Z986ZNJL23aTyqlrmFJdwE++kspmJNsT490aAl9VFhc6nzCOuCHoR7A4G4Rgc6murXunrCyWQ4Fh1tJfstZFkWVF5W"
    b"vqY7nEzFEody6bLNsgghaVgyZwyxSegHwrHeZC6sO5aMh1NaJHwLzUEAXlBMQhxuJpfQo6U6u9nN+PNpfgfTJiWk2KeQ+6gn7H6G"
    b"HZDQB3RqnRE9uo/9KXmUEJuBzQW3knfduZmpbpPwZridNyFO3gxhYb452vMZ9la4U8JdhoSWEtwEOyzhLfAftFmhtsZmBDVH/Ql9"
    b"n36QPS55ySgxuAfepsC9Et4O78icjIl02fXTGVmeK1tDt5Zo1W/u1aOd2S3NGd5sDqJp7oN3KfBuCe9hBU2bhI4E3kt+g6nfJ+H9"
    b"8AHSyL5ErDfOWg/ltZgPkWiWSbAiByQMsjI8yZSWSCW3hVPdXkD4iIQH+BxN69H26w2xaKeWYhS1iC6aSrIePybhQXiIdqpHS+xn"
    b"WW7PcV2mO6ttyu/7a/N57onSToRkvGweD8CR6j44KuFhNh+bzmrZAJ9g5zF0CZuQ16d8Ej6lwKclPDI28uXEMHc42dod4+Ux9aMS"
    b"Psuzs5PexnGGgcckHGegm4DrjeCiwEnaoDGqadMPpuoSuuaBE5CW8DhP6KGo2kXni+Ijg+e44BTtb1yL6hEXPEV7n6JBjHmUH8c4"
    b"TD7LceU52uJAiP7xKTsBX5DwRWZXQPM3haP6toQWZ/hpCWfgy+SzCN6S0PfqiYTe1Rq+RR8XiK8N9+hRPvDkHJ+HRQp8NVcXWSwj"
    b"VzDfr0v4BjtIhfi2GRJuhW9J+DZ8h2CktISRfGz/vxrLmFTqYmbggv9m96EdivWmXPB90lNnJBxX4AeW2NkZmrQOPcI79CMJP4af"
    b"mDvUoiWMjR2jggYz6SD2CvyMIlEuG44ym8na9ISeaKG98cA5mMOPR/lxjFf/awlPwW8myxzyZjH5ju7vKFcJ8qH9A+/yHxFmTG7U"
    b"OxT4k+U3sutlY4pZMr4AaX6QTf2NFJQId3Yr8HeE0rEKIgfpgReZ6p9ExXFBgf8Zb7q0ko5YfeygB15mylfJRjsZxGngeQkX4HVT"
    b"s/WxhJEzXG5pNsOgw4AvNtG1Ci0SZufBt4VTEb3LpPLACAqJNjYzPmsGzgV3Kegcv+g2raND7zIWjQ50SXTzWeSzQJiGWC+5QYIX"
    b"SJRYaMLrCdiVrEtxhhnKn5DSiGKJJexvPZnp6wxGXok+nEKKzExg7fJEdqMGwOOmSpyGl5mKClG+yfRZF55ZDCMM6ukSZ+BM84it"
    b"i7G5luaaK4MMulkSZ2OZmWkzsFknW+pMjsbLLPW40RYhMZmL8xScL/EKXEDJYj4i0lrSMFHD400S70MupOzdEUtR1GLJKiRWYhXX"
    b"IMlGo9Lo4hXbA+yzCL1I4mL2We4s2oVLaa+7wkmjxzTLJa7gvWT/1apHaHf0rhCdw4MurOHMtDMVPqC78GoKBuRDFQyOK4fqOkhs"
    b"oqrvTaViUQ9eg4voAV/nxxwF14x3F22GI8bVWCexHhtMrRrA9bpmWPbccZZtuG5roElDCm2kmILrEGZdnJInWi8xlNECnV0OMria"
    b"nAs9HnUh5Sme7lgifAs7pwgDj7mwhZTEtUq40wDhZomtrCSWtSEW6e2JWjbfiFskbmWbLzTiEs/JFs4CzmH0dok7sD13ZHOsS49w"
    b"cppvlYboOXS1BbgLb1Rwt8Q9qJFu3niIaf0mgJUZeoN5SJmd2KWgLnEvUvJ9+UWpzTOZWajpr/kgTD5JjmPnfcOwxJt4Hi/xuVbf"
    b"q/VGUhk8SxKR2INRU2HmNFu1SO+EEsu8biD1xPFmBRMSk0iWP+8ShKAVZiwuF5yTjawNNE002dqJk+/YEcrvilx4gI5O+41a9S27"
    b"XFw8A8UbvEXirdhP5pbQ4xGtU6+L0F5dHbiUhC1fIMM3U3itozKCUmXyzEYuWp+I9SXZsSt4h8Q78S4Sg4KZFhlfQFgrKN/hwsMI"
    b"66NUxGZKnMzbgO3tjUSMRrI3Yb518p5dRpMqYYtI6wlHDnHThZT9dyyqCHSSJfaHu/qjsf5ob0+Hnujvo1KSq6N+cj6d3f1dWoqY"
    b"pbRULxdFsX394Whm/nA82k/5eZj9ChdE4wuk8kUVlKThPRLfhvdaCRkVd4wiqwpMvCygA/wOie/E+1j3sb66zBVEnkuCkAffje9R"
    b"8L0S34fvz5SvhsqajXspW49G++mgxJBpV+MHJX4oEwo3x/ost7AaByQO4odNuGlmfDWj0rgdkwTD1fiAxI/ixxCKs2MyFlseCIUu"
    b"9YStxockHsGjxIeqzTglYqN8VgUuiUlosgi7Gj8u8RNIlUBROMlDMhHDUglfWuEnJX6K/a0rnNwU1yiV4nGPSPwMPmq6yXqtcz/X"
    b"V3zj4R2bIEZi5hIek3iMyadmoxLt7ug4D57AOxQ8mXu/YAzm+R9x4eM0e9ISzYVPkEvspoohYlQN+OSE1Ktb79xPqZcLnyaBNOtI"
    b"jVqkB0/BaXrgsxKfs0qK1iz3L5BRHNKTLvwS1dXRmAvPcNq7JkxmurOjgbL63mRKT6Z20rFw4VdIUUZJ68Kvct3dGYvrCn5tbFlk"
    b"ZckePIvfkPhN/JaptuxGGLd2mbp83BbBVvyOxO8iJe/2Pi2yH6FhkhJh3Mj2i9eE5yiik1c5J/EHnC5K49qmifwz0bnwR5RuriQi"
    b"nM6PWfz4mcSf4y+sVCya1FO5V208tQmsZdpfSfw1/sZMxDg7G3X2Y3M2StpnMP3vJf6BD53KMSIbu7lKaoklw2wqBfgC/knBP0v8"
    b"i5HcjOdFK7DmsgrMc/g3iS9mYjwjmN11WtyNL+E/FPynxJf5YrN4nPyc0Ot7U0z1L4mvGHejCePqE+dS2YLn8YKCr0scETDmXqte"
    b"S+p8ocaJb2OU3WWC7+Zy7zJMkvkWttYthLApwi6FQ1B+Pid7l91JJQuJQpumRbv4ws7sk2iOLW3rdlPmNr1pArFFxDoVLincwmPW"
    b"APWHUlxXzgpMPqS8vd4jpChURJEUxaIE4bLJhCZt6karLWaaFB+N9vo84UwR3nF1UxuVxAkvCDFFCr+YSqrXDC/Qoif2xhI97HOu"
    b"vNiNPu+RfoBMe3GdMY7LMJ2LT48oFZdJcAiVEoZA6A2oyfiJfoYUM/mDh8O44HEJcgKSI9qiBNeKyVQBeESZFHPEXLLihJ6MRQ5Q"
    b"yhIIXOLHCo+YL65QxAIpFgpK8H1jSdbRg/akiJI7PaWH9jYeJOFyru7HLZ+ccK2okKJSVJn2ZZ76pHGq2ic4A75L/xQPWSzFEstv"
    b"15lZv1iGkMqfYvTXZS4wA8k1Gdh66z6UlZfpWLjyfmt8IEOUZTABkCx3CToaLkPBqZ44W36NFFex2bu2tO6ua20IhRRxTcbwsuvf"
    b"FNejm+K8fazQWilWilUUgvsS4ZSesb++vEqb7AZg8lPQ3jTZ3Pm32CWoFCq0bCZJTjepK6JuwhIaYvFDJhu3aBDXKqJRinXiOoSy"
    b"sXTZw56lp4XWtW1qDjXsbt60tZEy/6Y3GlHLU4Sk2MD8SzY3tjTVNTTubrwh1NoW2ngdq7BJimaxkXxcT4zteftFdDcWNl47OZPm"
    b"1Y4iWjJmb2xC48FO3SB3ic2IvRxOd17XXrYzVVXbv6sisCYYGL1op140tnPRmkymSWknu5xyzjYJXGYiMxf4RG0lp+XlO5MV7cF5"
    b"u+gVaF9Sfc2uyvL+AON7E3x7VZZzmV++hneOBwQNasrsacDu6l23Lq1auuw2GjdKa6S2/CiL7R295zfzXi2xTx9LkAWPMmdRbl1W"
    b"teK29urFu6xebpswJGVZBhPMNAiYbZevof/6A2aGnWWdzW2ys+akOeXlgTWr5vdntFzugXtEmxRbxFbyaZ2UKIT5Q8xFPlHluegn"
    b"02kgbfNteULvobRmkosNmqKQDLRzf7MWN/JRReykdKqdjvmNZBjt+QLGHuKVNwkiY45oPR1d2nxr0vlLJ3WWWycSLxm9585n6OMj"
    b"ReMB4xPlVkXsta5G8pMogsoH70T/Sz5tZWfE+mheUh+LpbjwiTfrqe5YV7IEnMVO0UN5nYhKoYkOl4gb6azhM4NYIijIzg5cXDTi"
    b"wPfHoleKTtFFvT6POCgOKeIWKW4V/da1gqle82v24iZDJySEtpfCLk1F7qUnt3c2dxutQabM68nPUMCa3xSL7e+NX/yDxJiBbYfi"
    b"+r+HNKe8+NjyidgGjSoYig21pJI3e8Tt4g5F3CnhAUF18/wJ1Kb05mecdRk13P//r4Y8f/iQKd8vsiRKUEJRSmCMD9acPihWTqYI"
    b"qtGvuCShFXGPdcM2OSmC0ySGpbAVBADluZfxZ0BqFVDbAU5AsY16pcCX0gCOiscBjwH/c4sbxHYLPZsG83Bfhe1pUIbB3VR5CooB"
    b"hsFnErv4Q5lFfJL4uul9f9Vp8FelQR2Eoso0zKbmFYNgP1ZZdRLK6VftiOyh1xL6LadmxTDUBF0VqisNQSZTlYo0rElDQxpCJe40"
    b"bPI70rDZbDkzreph2JLBq/bcjusktGeouHMjdzzU2cYSo9gBfPNjmwrnYYECO2kFd8HN1gqWgzC0MbPiNKgkxe7j0JGGbm8kDdEB"
    b"UOxDYLc9kuXiADF9LXkK/v5jMsC7qFdKbwepYAqtOzEIhfTqLS2Bh2lpT8KG7Y/DoaBD1DhZM0GFkLu9t6ShP+hSXc/UuG01Hr/H"
    b"7z4Cx1SX37MsWKAWEEVQqtJg9gFVDsMdA+AcgnuPw90MfWuw0FZTpBam4Z0DcJO9plgt9Ben4b1nwH24WAyNvGT1zaUES/zF9geh"
    b"RC3xfjAN9w+C87AT/c6PkHAVlaqilpyCDwPwEPseGlRq+321fdEev1N1DMNHeZIjNUVDI+/3F/HUvR+jYYc9ODSy0e/8MHir7TsX"
    b"2ffQfqi0Yx/P0fd+KPTDCMznvzCqVaBMAUUR7QpsoP9RgemK2IWk9wuwkDGgXACpwH14HjxYfJ7/4EZxvAKVI+afKF2Ewb/A4QMX"
    b"V9rmfigP0H74aae+Qtr+zwHw0esz9oeggN6P2Y+wTT4HJwbg7spn4UTQrtrT8LlB6OX3cNBRwQvxPuF90mar5tU7bDbGPM2PZ9Lw"
    b"XwNQy83PD8Jyfn/pJHzFwB+FeVb/rEF6lI6PajD/WhUx+uYQeE3W3/V+z2TNYpwbgBYS41zQTsL98Dn46SCs5TE/DzoyM/+CH780"
    b"Zr6CGQzDr4JO1XkapqlO72/T8PsBKGTOTmMa4vnCAMwjni+YS/vzIPgtQf5Cy/qrOTeRvTgAM4jsxaDdQr9E6H9k0S+b6Jez6H8R"
    b"+pUsumwAVhG6zJzkNZboORgZgIDqfBZGWPo0omG1U63xs71P+NCeYYCOAThW+Sw6gnZbjcPvIApUjpC+7XTw0UP8jEZRUOGl3qkq"
    b"p6HfBJWegYTZ8p+BboM3qmm8XFXSOEd1kqd5mE/KRpU81x2D4PbhwiFYZI4oH4ACpq824EuGYCr3lvkdD3L/yiFwkojslkidPrxK"
    b"dZniHnaQtd9IQl8zAEtI6GuMVWPtIMzl90pjndPMdeIqYpy70NUDNg+NWR20V9n4pLRvqnEy3VpaGq3Kx3Jfa8l13QC7QmpsYM9A"
    b"ztTokz+rZuD1R0ybcnm/68Mmyz4JyYaIG3ORm0ykrcbtdzPyTUfE3arid6exLejhCbepHsM/O4dEF/dv8LufwJ0CDNeDHex6zoBB"
    b"2c1t4kvg/TabYLqYAqqHzbBQLTzD1qWonlGzHhJetdD0Oz7s9WFfGg8Fiyzv7sPb0nj7AHjVIh/eneNga4r9xYNQyuC3EJglw+dt"
    b"vJ40vjWNbx/Gd9WU+Et4MR84go/Rdpb43bY03h8sVUsprLAejMfyPQ/x2PtUl1pqLRFv5Z3hAWn8iPl6MOjNQB4egGbVa1h0o+pl"
    b"k/apvjSS46jh2T7Nj8+m8fggLDCajPwc9S3LLvVh2ofDfqe/xNgPr1rKqvERSzw1AOuJJZ4KTuGFPWWst0adksZn2G2Q3NVHiavZ"
    b"P8v95UfJJKlPh50M8vOGQX6RBTpjnuLSHD3Dw/7iAVBVnw9PG5xpxJeNEQtphJ3ZlRtzULg1dVSaE3unVI8PuNkw6y/JtooNrs8P"
    b"gUMtzI23vtzOlNzgOyU3+B4uwaHXmw67cejCoSGopdNwdgBW0Gk4a3qIr7PfeKZGsdW4/C4/nf/LVKfftSzorlDd5M7w24dddPJ+"
    b"l40p+HlYPo0ixgEFTlAAKHoF4DVoXTBr1muw9gIUK+jAC9DKoQGUwlJHcT29X4HSV8CxfASWgcuII5+0ggiuBlSwkXifp6EwfebM"
    b"8yAo/Myl9gWKNtipYPw8LCEe52EpPdcScgr9iulXSUTyPISJ3QVo4ciEp3i2VwGn+rmBI9DCf7k6cUIaaUQvg78Z+tAAECH3dhIV"
    b"bBihnOTfHC6MEKnwiksvmQNQqHaAZzJ6E+0Yj4ZXQYzADHDnIojdWUXsNnnOAPsYHGePT8FvrNzr25R7ueg9UGHEwuIKioXNVWn8"
    b"3hlw4GPc2Fidxu/78IeUtwwYMAL+OI0/IXeaxp8GHfT8pRkPfUT520HwEOR3g0yqOs+AYhuCYtX5BP4RgRB/3VOjqPZqjhSOk/j3"
    b"Pfz8nz1+ZU+lcRZ9fMJfrTTOoVJNfgkfy6YzC+kknOetOXcefKSy1yGg4FwFX1LwBXRdTzZRjWsJTuvZDjus9U0Hm5FbFg3jaxXH"
    b"BaaFkhYFzBRKPFxEZlNuu0Hne1KUbi/ZUnFK+AAeF9PSYvoxi5jqRYv4AiXyrLSjFT5x+RNitoBhMW9wNNNsHhblG6ufqTEjq59S"
    b"nvpqv2MZa8k88hxU06J6AObze9EAzFQVn1hq+V0oUonS8ZSnig8gh76naaLlxkQbq6uOiyttT4urh0VwWzXBVxtwx9Ni7XbbcVHf"
    b"ut1+XKxvHRbXbyP1NR8zColieEhsghL4qPE21Xk1KCUj4AWnQkYndLYnsc/MB1cYBkMH10Op3QhcxQbNNKR8Gg4uEc5WMlMNrVFu"
    b"7xNvGhatJ+Bus0IR4ibO6MEmDtBvv4jQ7zYaEzP6N4sk/e4mCr7VlnheHKYC6C3ireJtoP4v5dciSg=="
)


def install(session: Path):
    try:
        code = zlib.decompress(base64.b64decode(_CODE, validate=True))
    except (ValueError, zlib.error):
        raise EpisodeError("ward_oh_observer_encoding") from None
    if (
        sha256(code).hexdigest() != CLASS_SHA
        or sha256(SOURCE.encode()).hexdigest() != SOURCE_SHA
        or code[:8] != b"\xca\xfe\xba\xbe\x00\x00\x00="
    ):
        raise EpisodeError("ward_oh_observer_pin")
    jar = session / "ward-cells.jar"
    with zipfile.ZipFile(jar, "x") as archive:
        archive.writestr(
            zipfile.ZipInfo("META-INF/MANIFEST.MF"),
            b"Manifest-Version: 1.0\r\nPremain-Class: WardCells\r\n\r\n",
        )
        archive.writestr(zipfile.ZipInfo("WardCells.class"), code)
    jar.chmod(0o600)
    return jar
