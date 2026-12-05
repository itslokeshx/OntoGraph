import com.sun.source.tree.*;
import com.sun.source.util.*;
import javax.lang.model.element.*;
import javax.tools.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import java.io.*;

// Emit tab-separated, base64-encoded source paths and symbol names for explicit calls.
class JavaCalls {
    static String enc(String value) {
        return Base64.getEncoder().encodeToString(value.getBytes(StandardCharsets.UTF_8));
    }
    public static void main(String[] args) throws Exception {
        Path root = Path.of(args[0]).toAbsolutePath();
        var compiler = ToolProvider.getSystemJavaCompiler();
        try (var manager = compiler.getStandardFileManager(null, Locale.ROOT, StandardCharsets.UTF_8)) {
            var input = new BufferedReader(new InputStreamReader(System.in)).lines()
                .map(s -> root.resolve(new String(Base64.getDecoder().decode(s), StandardCharsets.UTF_8))).toList();
            var opts = List.of("-proc:none", "-implicit:none", "-classpath", args[1], "-sourcepath", args[1], "-Xlint:none");
            var task = (JavacTask)compiler.getTask(null, manager, d -> {}, opts, null, manager.getJavaFileObjectsFromPaths(input));
            var units = new ArrayList<CompilationUnitTree>();
            task.parse().forEach(units::add);
            task.analyze();
            var trees = Trees.instance(task);
            for (var unit:units) {
                var src = unit.getSourceFile().getCharContent(true).toString();
                // javac indexes UTF-16 code units, and the archive indexes bytes.
                var offsets = new int[src.length()+1];
                for (int i=0, size=0;i<src.length();) {
                    int c = src.codePointAt(i);
                    size += new String(Character.toChars(c)).getBytes(StandardCharsets.UTF_8).length;
                    i += Character.charCount(c);
                    offsets[i] = size;
                }
                var positions = trees.getSourcePositions();
                String file = root.relativize(Path.of(unit.getSourceFile().toUri())).toString();
                new TreePathScanner<Void,Void>() {
                    @Override public Void visitMethodInvocation(MethodInvocationTree n,Void p) {
                        record(n); return super.visitMethodInvocation(n,p);
                    }
                    @Override public Void visitNewClass(NewClassTree n,Void p) {
                        record(n); return super.visitNewClass(n,p);
                    }
                    void record(Tree call) {
                        var elem = trees.getElement(getCurrentPath());
                        if (!(elem instanceof ExecutableElement)) return;
                        var declaration = trees.getPath(elem);
                        if (declaration==null || !(declaration.getLeaf() instanceof MethodTree method)) return;
                        var target=declaration.getCompilationUnit();
                        long start=positions.getStartPosition(unit,call),end=positions.getEndPosition(unit,call);
                        long decl=positions.getStartPosition(target,method);
                        if (start<0 || end<=start || decl<0 || positions.getEndPosition(target,method)<0) return;
                        String dest=root.relativize(Path.of(target.getSourceFile().toUri())).toString();
                        String name=elem.getKind()==ElementKind.CONSTRUCTOR ? elem.getEnclosingElement().getSimpleName().toString():elem.getSimpleName().toString();
                        System.out.println(enc(file)+"\t"+offsets[(int)start]+"\t"+offsets[(int)end]+"\t"+enc(dest)+"\t"+target.getLineMap().getLineNumber(decl)+"\t"+enc(name));
                    }
                }.scan(unit,null);
            }
        }
    }
}
