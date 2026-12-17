import com.sun.source.tree.*;
import com.sun.source.util.*;
import javax.lang.model.element.*;
import javax.lang.model.type.TypeKind;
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
    static int[] byteOffsets(String source) {
        int[] offsets = new int[source.length() + 1];
        for (int i = 0, size = 0; i < source.length();) {
            int codepoint = source.codePointAt(i);
            size += new String(Character.toChars(codepoint)).getBytes(StandardCharsets.UTF_8).length;
            i += Character.charCount(codepoint);
            offsets[i] = size;
        }
        return offsets;
    }
    public static void main(String[] args) throws Exception {
        Path root = Path.of(args[0]).toAbsolutePath();
        var compiler = ToolProvider.getSystemJavaCompiler();
        try (var manager = compiler.getStandardFileManager(null, Locale.ROOT, StandardCharsets.UTF_8)) {
            var input = new BufferedReader(new InputStreamReader(System.in)).lines()
                .map(s -> root.resolve(new String(Base64.getDecoder().decode(s), StandardCharsets.UTF_8))).toList();
            var opts = List.of("-proc:none", "-implicit:none", "-classpath", args[1], "-sourcepath", args[1], "-Xlint:none");
            Map<JavaFileObject, NavigableSet<Long>> errors = new HashMap<>();
            var task = (JavacTask)compiler.getTask(null, manager, diagnostic -> {
                if (diagnostic.getKind() == Diagnostic.Kind.ERROR && diagnostic.getPosition() >= 0) {
                    errors.computeIfAbsent(diagnostic.getSource(), key -> new TreeSet<>()).add(diagnostic.getPosition());
                }
            }, opts, null, manager.getJavaFileObjectsFromPaths(input));
            var units = new ArrayList<CompilationUnitTree>();
            task.parse().forEach(units::add);
            task.analyze();
            var trees = Trees.instance(task);
            var offsetsByFile = new HashMap<JavaFileObject, int[]>();
            for (var unit:units) {
                var src = unit.getSourceFile().getCharContent(true).toString();
                offsetsByFile.put(unit.getSourceFile(), byteOffsets(src));
            }
            System.out.println(Runtime.version());
            for (var unit:units) {
                var offsets = offsetsByFile.get(unit.getSourceFile());
                var unitErrors = errors.getOrDefault(unit.getSourceFile(), Collections.emptyNavigableSet());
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
                        long decl=positions.getStartPosition(target,method), declEnd=positions.getEndPosition(target,method);
                        if (start<0 || end<=start || decl<0 || declEnd<=decl) return;
                        var targetOffsets = offsetsByFile.get(target.getSourceFile());
                        if (targetOffsets == null) return;
                        var callType = trees.getTypeMirror(getCurrentPath());
                        Long error = unitErrors.ceiling(start);
                        boolean valid = callType != null && callType.getKind() != TypeKind.ERROR
                                && (error == null || error >= end);
                        long siteEnd = end;
                        var parent = getCurrentPath().getParentPath().getLeaf();
                        if (call instanceof MethodInvocationTree && elem.getKind() == ElementKind.CONSTRUCTOR
                            && parent instanceof ExpressionStatementTree) {
                            siteEnd = Math.max(end, positions.getEndPosition(unit,parent));
                        }
                        String dest=root.relativize(Path.of(target.getSourceFile().toUri())).toString();
                        String name=elem.getKind()==ElementKind.CONSTRUCTOR ? elem.getEnclosingElement().getSimpleName().toString():elem.getSimpleName().toString();
                        System.out.println(enc(file)+"\t"+offsets[(int)start]+"\t"+offsets[(int)end]+"\t"+enc(dest)+"\t"+
                            target.getLineMap().getLineNumber(decl)+"\t"+enc(name)+"\t"+targetOffsets[(int)decl]+"\t"+
                            targetOffsets[(int)declEnd]+"\t"+offsets[(int)siteEnd]+"\t"+elem.getKind()+"\t"+valid);
                    }
                }.scan(unit,null);
            }
        }
    }
}
