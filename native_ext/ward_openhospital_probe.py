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
                    walk(w, w, new int[1], packet);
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

    static void walk(Window w, Component c, int[] next, StringBuilder packet) {
        if (!c.isShowing() || c.getWidth() < 1 || c.getHeight() < 1) return;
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

CLASS_SHA = "2d810a26890cf9c6b81d0cb8a64b4ab76f0ed06030625429d09fabe354ec9819"
SOURCE_SHA = "c5b731cdab18d9f35b3d10cd7b0dae96d5da3069837e82603a24a418f6840106"
_CODE = (
    b"eNqdOgl8FOX17+01s5sPkuyy6IAHKuomISCCkSZeSQyymJCUcEiCwmR3QkY2O+vuhBCaYqv00trTti61VsE2tepfoXSNIgppC9Xa"
    b"y7b/3velvU/rEaDvzewum80m8iu/387M973j+9773vmF50889QwAXOnw+8ABTglcAtzgQai4Wd2mLoqp8S2L2ntu1iImgucKPa6b"
    b"VyE4Q1XrJJAnIHWaST2+pQx8UCaBEDADZiL4LXhcNxb16jFtUYdq9iE4jF6EhlBrMW1D9+SpqtbJHBr8tOEKAZXgp60kB+II1aFS"
    b"eFUF/FYPxONqT0xr8MEsCEowW8AZcCbCHEbZvig1qPOi/Fxr6jHd1LUUQpke32Zs1VpVU0sinBEqxa9qnQ/mwFwJzhJwNpyTk1kd"
    b"NBetJq0RbkxDkPRUS3/CHLJ01+WDeXCeBOcLuADmI8wu3MPKZqM/YcS1OCl85hbNXKendFpntXUCs0NZmSawb+AdXCTgYgghyBEj"
    b"bqp6PHVqwxORq7q8hF4toAYWIOB2+oV5ZqGARTzjHtSjZh/PLBZwqYUzxKOlAi7jkadP07f0mazHywUsg7cgCFpzm5Y0Owydt31F"
    b"wbp5aRrC4VKzBfJY1CRLA1whwZUsDplaeR68Xo9HjUGEQKiYhBXqgGsENEITKYCU1hxTUylGLTQBa5L4XwstEiwXcB2syPE/BUeY"
    b"QfSden8ipq1S++noZk1gkrVLH6yE6yVoFdAGq0jTxQhNA3osykbjURMJLR5FqA1Nad2T6Sz+Hcz8rQhnhZqnR+xkxDWMGJ4OcR2s"
    b"l+AGARugC8G7Xk1Gm7VYjCR29tQtRbjotDbY4IWNUC3BjWSdE4+BAYt9IMFmASqr1p0iioQXIhCVQBPQC1tyEWOAfGxRqxFR2Tdc"
    b"q9vbaff+1mJQA3PTBdwMW8kXTaPVGNSSzWpKO7XZQuwSm5WhH+GOUCihkkPHzWE12q+nUroRP/WVGs4C5+WnquZVXd2np0wjOVSI"
    b"l/+cFyMgkaUKaIhNUtumGwOpwrk+I5XQTTWm76A1aIIFMgQk4BYKCf2qGenjMBMspXmy6RSYEgwI2DYxrBQECK+e6uwzOG4w9nYB"
    b"Q7DD9oD17MRWtAkzaFjA2xnkJdAKy38luDVrt/nIs0bt6dGiHWpc88FOeKeA25ikjEgI0mwMxE2e3yXgXfBue76JJqOpRpNjTXiK"
    b"0LQT3ivgfXAHgo856WZMY4JgKWO10N8v4C74AEJlbuGsuJOXORVGmO5DAj4MH7FlDFNEmrBKTkgGWNh3C/gYfJyOgbCXG6zMysLg"
    b"ylMW3j0C0rDbjsU82abRTiN0aheHirCLqLOIxORe+JQE9wn4NNxP4aQUEmkzZSkge2wlLSLMLrxHwF7LerIGKsNnyNMMs09L8m5H"
    b"BHwOHuLMlWqx8lOUteAiLXQx+GEBj7AxefNgGf6PDCaqp6wR4zwuYB+fewXHQS1GJ6lFw/Gotl2GL3A8i5j6Nk2GvTJkyL5MtYe3"
    b"NSrgSXiKwP1qcivHvVsLtGNH7obW0mmuoZTZTBZ/8kwuoZQIdlyePF2U3Bt7SMW0+6YB0zTiPjgID/PjWQGHOVqxHazRtps8R7n5"
    b"S1mPK3SOGPnFGHxFwFE4ZhuENblCU61Qf35ooqmZDMwS2jhkC8+xTz+PcM70mLzQCwK+njusKFUk7ORjcB4/6Cy+TcqOqUPGgCnD"
    b"d8i3+oykvoNTf4wRhmX4fzpXTsp6xJ76gYAf8rnyvpuN2EB/POvSz8GPBfyEXXqGFR14fT4JhpzHj58L+AX8spCyzYhqMY7CpSS2"
    b"xCjAayiDX8NvJPitgN/B70lPb05iO7E9wYoNv8k6pNiX4Q8S/FHAn+DPCGdPi22HlpygZNpJPr6LpxGG8mQO0TrDvwr4G6/jJz7X"
    b"ar3qQMzMwXkn/xDwT/iXrTB7mXVqbGBSLWHX1aSeV+A/Erwq4DV4HeGC09gESZizvsLpgsxwTah1svk2TF68qys8VURdB+MCjsMJ"
    b"ih8mOcZUdV3JGrNEKqY6ElyRmJ6Q0UG2232TWrvjRhldCNQzSOgRKCEh+ZJaIqZGtMYYWcGy0OkEgpKr+ahabqRMbJqc0qwM35Q0"
    b"BlN8QhIKgTOQGhSPdsuAGivOwVndVHXJWIGwIk51YK5KyL2tud6BWMz6SA0k7bdG6SVqfVIxmUVS+/XYEH/KSA1Lz8LqUIRsfFiP"
    b"DseN4fhAf4+WHB6kaowLjGGKxJG+4Sh1HMMpUzUHuK4wtgzr8dz6eiI+nNS26BzMuKYorjGqFlZTO4CzBAZxtp2luT5iENlrqES9"
    b"PYZnClRwDuveGGzMVfEl6uywD8/CsyU8R+C5OC9XAVoqa7NaO2e/Sv2EO0Q2FWbG5wu8IFdDrDYGswFnDC8UeBFebM/bBszdjUJ0"
    b"XVNUEWNYJbAaa6hiz9PkfKEqFA6fru+OYa3AhbiI+FDBllCT2ik+V4ZOi8mUDjOGiwVeiktIMXqKSXLpM6sS7vvwMoF1HNVlPdWe"
    b"UG8Z4JyCywS+BevtANykRrZuSXJhVXReFLwMW4QrBF7J6LPzKZpO9xSdD69GIeE1hSW6RczrL5OxmVZPZbcmYwsF2z6qCGNWVYjX"
    b"kS9MTNR9WmRrk7FdxjBtSM261CmL9OFyvF5gK7bZNUNHUuvVkkkt2qnv0Ipa1mv1fi3OpXGDF9thoYQdhYVtHsrApcy3U+AaVpaP"
    b"6tz8hteRnQ1pKRlvQHDEDRm7eJWrdbL8jT3NxGEgZWopcyN5mowbSfdWoS3jTdySRIyEJuHmifW01TBTYMBN2CMwglH7JPJna/XS"
    b"Vd1ThEnsFbgFyfpdg2qMOpXmKUqfIsruacsXvLm4AGlVe7SYD3V4lgNYv8A4ly3CarJaKckQkowJirJXMDwpMMV1oo+iSNJMrdfN"
    b"Pqa9mx/30AMHBbX+Q9lqOZ7SzMJ+mXdqTzYw7tsEDuPb7RqJC+hTiayorJZgLuO/Q+A72e0Vzn/5uoSrqw4jpbOxluHtuEvCdwl8"
    b"t1VrFvMiwbJrWRUxM32vwPfl6hcGMLvr1IQX78T3S3iXwA/w7UR50f7pVGJar8lYHxL4YeuCI2nfX9wLwz68Gz8m4ccFfgLvmdCc"
    b"NlGbyV0x9ywtcQ7YSW6wq1qLUeZnoWTRu/GTEt4r8FN4H8J5+QupSJ+apK3QGavxKHfd9pi25l67ZvmmZVSntk5CziKxTvF+gQ/g"
    b"HruvaxoyuWU8JzQ1SVV3kw8fxM9I+FmBI/g5hDOn2jRpU7O+1hi2BbIndTeVSKgSfp7KpsJjWkPemvQD4iMCH0XqIspVKw51aMle"
    b"I9nPUe+y6a7l+Iy0beQJixotulZKaVqcgzQ+hNSEuHEfFUOh8JtgV61j/C8IPMC3lm7L3GWk1kRwTl2YpARPwaAMfDgq8EmkHkVK"
    b"aikjto1iUyh0mjeOPnwaD0n4jMBn8TD5yUSU5fSgM5lJhatmauHelu20uYL7tyLxu/jOxumDBvySwC/jV2wjsyNFynKt7kkBhG/F"
    b"TCb5qsDnsumj0e7E8GsIZulKZ7gxdxURSl2dm1uRvdlgDeYGWVjVcJY+lEPKM5g0kaqS8eu0D0vLZn+Czf+bAr/Fti+v7dzU2Nkc"
    b"Dkv4Ys768kpoT2jx9gSfIWv1uwK/h9SqlA0mdVPLGeFgSc0V3uWRrXfy0cYjuaq2lCt0t061dulzlvEHFPqzhpOiQJ2iZPGjSSI0"
    b"G4khm40Xf4I/lfBnAn+Ov0CYNxEv7/F5fBK0cU17W7h5U1v7Osq857e+GUUDL/Ergb9m/hWrWzpaG5tbNrXcEO5cE151HavwtwJ/"
    b"h9RXufoNNuoN0+hu4lyxdgoWLakdCV/O2b51CC3bI1pWKlczBRFyLaqp+imXTnGDQZl7BkkY2dqmJqy6SsK/Ug7vJjv5O5GUTLAk"
    b"dEzt74mq87O85y+e0rPWTUa+BGHJNAopDist26xLacq//8leH5RGkfA1ys+T/ZQ20GQYJhfniTbN7DOiqQrwlHvwOBcKJwT+A/9Z"
    b"4aBO6NzQ9Bso9zgcROJwCvwX/ptGbp/D45AkhywcXocv20Xb6rX/SrGo1ZKcVlV7KRKTs5Kx9ReOXig8kyyRvckVZHUUw+a3GsbW"
    b"gcT0ty8TCNcMJbT/DWgvOT1t1WRos0plNUUK0rQIxykBWLf2HH6lbE6THNTXXXhagkqOiuxNzNSo1CPayLCYOmIH8D8vHaAbPJT7"
    b"/kCjSuDWFsBd/QTgPhsB/4h/yoLPJSImC1Q7D4E0Ct7WmqegHGAUAjayzFdnWeQDxNdL73sWHIXgggwou2FmTQbOpc8Ld4NrX82C"
    b"A1BFv1p3bDO9LqHfEvqsHoW6erlakTNQz2iKVJ2BqzPQnIFwhTcD7UF3BlbbX57cV+0orM3BFVfhQD4A3TksHtzEAx8N1vOOEf8M"
    b"3LM7Z8M4XCTBRpJgL9ySlWAJOCxtnFV9FBTaxab90JOBPn8sA/E0SK4RcDkfyXNxg2MO9SkyF9A2A/c4sQsCuK4iuZNpCNBr0PUA"
    b"lNH7ba49rIMjsDMNj9Qchp31LmedO+hWXBl4xx5IKy6W8/Z6j/3xnnpJ8RyFYUU6CoP21J3HoN/++uAxiCgupvxoBj6hSBn4pOIh"
    b"xT4InhEIK3RQD+wG2f/gCNTYBJ9NQxmjf56nHx2BWTx4LOi+n4b7R8DtP8An4FI8/i8qstNJ2n1ilxtHTkZovwfTsJD2e7DeWvDQ"
    b"bpjH72dojTQEq+1tHPE/6j9g0xHFWNopEcVYvWuBc+NC1+bu9joPY32ZZCJxArzhr2Z39LU0Hzl9fKNeZhNQrDGdWy1PfnMP+HkJ"
    b"2f8t/4s2f4YtYdh3C2Dfs2HOOm/Qy7Dv73HcpkhBsoEf1ft4uZ8qPssKPSOOCI9/FvQ+Cb9yQH2ZUpaBl+qFIo6BhfkX/ia2NP13"
    b"p9PBeP+WQPGNwhv1M5QZx1hmSfHRoiftRUcclcoM21ACiAF0ZtBdPzNrwwH0ZrAsDX5lZgDLC8yorjxYvhsqebqSpnln+JyTxclg"
    b"IINnjOLcuopgBQmD5+3Bx+gYK4JeYj2/vlKpJOdhNViPJZsfYNq7FFmpzIqIO/hUmCCDIfu1oN6fm7kkDW2K/wjMS0OL4j8M8+oD"
    b"Cq24NA11vNrl/GjI4FW74SLrk4GNNE7DbFZ3ZQCbAnht0BOssI7Dr1SyagLEEpenYQWxxOX1s1iwFZa8dcqsDK48gKt437V7ias9"
    b"fiuPl+yF2TxenQZvANeOgCeA63lDx2zbqizQM+wNlqfhTCUQwA0WZ6LoZuN9kAhczK3KWoJiiq2iyoIAM6u2OKrkY0mwIv9VbjG9"
    b"kZgqMwqDSqBwMKswwswqjDC7KnDkRNsuL44c3zECDTVHcFMaltYcxk31bsWdQZW82/NMneSsk4NyUNpDwniC8qX13mrFu6B2FLVd"
    b"Mjnd7/OBCh+BmjPgOJRLsBOPQ6cEcySQRKVrZiO9X4OK18C9+CRcCrIEDRKkJPyLBCslGAOU4DniMs6kc+bOHQcHjsP59H0c5knw"
    b"sgSvjMMlxGMcFtPzGgLOol85/WoISYyDTuyOQwcBJVzeRK/XAWcHeVk8CR38vxAmL0iUaG2R+TMlIdsTKWu0kbFWnqQQ+z+SOyxs"
    b"iSWuPG0OACcpVPumwrfB7mIwvA6OkzAXvIUAYrdJwr/ZPOeCawKMk+FxOJFNJS9SKpHpna4+gnoayqsPo962IINbj1Fz+Dh/rKrN"
    b"YCyARgZvSVtzNGlmcICiZga31bvpuYPthQImYe7cDT6auXU3oyqeYyA5R6Bc8TyJtyEQ4D2b6yTFVcuZwH0A79jMzw9uDkqbayyn"
    b"C7Arf6TGcjiplgIQPp7PYxeTzY+TPlAfhwCp7ASEJLhXwjslvB3l68kmavEamid5NkBXVr454LRS5cxR/Gj1fkxn8NMZ3MtMocLH"
    b"lWK+gnBZeIGD+NCGirXVT+HDAE/gYxncvy+LTDViFvk41SWstL3VAfzik/iEA0bxINcEB2HlhifwSNsojq2qfabOzpxByqhNtUH3"
    b"pawl27k5aWbwaBrm8/tYGs5SpAA+nw2wMFMhTNfTvgXsapzfDtFCL1gLrapdsB+/4TyE3x7F76yvpfnvW/PuQ/jDDc79+OPODa79"
    b"+MvOUfzNelJf2z6rLiqHB/AlqID7rLetzmUgVZwEP3gkMjp8he0JX2WTOQ5LLYMhx/W9Cu6TcDkbNOOw8l8C8tHXiX42OBwucOIb"
    b"OI5vWF8nHUi/MoL5CedBvNshwOuY4Sh3VILyX5sEcs4="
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
