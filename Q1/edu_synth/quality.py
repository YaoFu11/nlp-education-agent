import re
from decimal import Decimal

from .review import issues

PRODUCT = re.compile(r'(?<![\w.+*/×÷−-])(\d+(?:\.\d+)?(?:\s*[×*]\s*\d+(?:\.\d+)?){1,6})\s*=\s*(\d+(?:\.\d+)?)(?![\w.%/×*+−-])')
BATCH_FIRST = re.compile(r'[（(](?:batch_size|batch|N|B),(?:num_steps|steps|T|seq_len),', re.I)


def checks(task, text):
    failures = issues(task, text)
    if re.search(r'给教师的|教学策略[：:]|让学生(?:自己|尝试)|(?:指导|要求|帮助|建议)学生(?:先|去|将|进行|完成|思考|计算|尝试)', text):
        failures.append("internal_instruction")
    flat = re.sub(r'\s+', '', text.replace(r'\_', '_').replace(r'\times', '×').replace('$',''))
    if re.search(r'\.repeat\(\w+\.shape\[0\],1,1\)', flat) and BATCH_FIRST.search(flat) and not re.search('permute|transpose|转置|交换维度', flat):
        failures.append("repeat_axis_conflict")
    if re.search(r'法语到英语.{0,45}目标句.{0,25}(?:Ils|Elles|Nous|Vous)[a-z]', flat):
        failures.append("translation_direction")
    if re.search(r'\d(?:\.\d+)?×(?:\\text\{)?[“"][一-龥]', flat):
        failures.append("string_weighting")
    numeric = text.replace(r'\times', '×').replace('$','')
    for match in PRODUCT.finditer(numeric):
        if numeric[:match.start()].rstrip().endswith(("+","-","/","×","*","−","÷")) or numeric[match.end():].lstrip().startswith(("+","-","/","×","*","−","÷")):
            continue
        expr, written = match.groups()
        value = Decimal(1)
        for number in re.split('[×*]', expr):
            value *= Decimal(number.strip())
        if abs(value - Decimal(written)) > Decimal('0.5') * Decimal(10) ** Decimal(written).as_tuple().exponent:
            failures.append("product_mismatch")
    return failures + content_flags(text)


def content_flags(text):
    flags = []
    vocab = re.search(r'(?:词汇?表|词典)\s*(?:V\s*)?[=＝:：]\s*[{｛]([^}｝]+)[}｝]', text)
    if vocab and "平滑" in text:
        tokens = {t.strip(" “”.'\"") for t in re.split("[,，、]", vocab[1])}
        if not re.search("扩充|加入词|扩展|<unk>|映射到", text, re.I):
            for token in re.findall(r'P[（(]([一-龥a-zA-Z]+)[)）]\s*[=＝]', text):
                if token not in tokens:
                    flags.append("outside_declared_vocabulary")
                    break
    if re.search(r'条件概率.{0,20}分母.{0,15}(?:词|字符)|分母是.{0,12}所有词', text):
        flags.append("conditioning_not_denominator")
    if re.search(r'<unk>.{0,90}(?:并未|没有|不会)丢失信息', text, re.I | re.S):
        flags.append("lossless_unknown_token")
    if re.search(r'若将输入改为|将序列改为', text):
        changed = re.search(r'改为["“]([a-zA-Z]+)["”].{0,35}上下文变为["“]([a-zA-Z,， ]+)["”]', text)
        if changed and not changed[1].startswith(re.sub('[,， ]', '', changed[2])):
            flags.append("changed_context_not_prefix")
    return flags


def contradiction(evidence):
    return bool(re.search(r'关键条件缺失|无法精确求解|无法唯一确定|存在事实错误|无法算出完整|在严格语义学上有争议', evidence))


def contrast_flags(task, reply):
    if task == "diagnose" and re.search("因为|原因是|根本原因|这是由于", reply):
        return ["cause_still_present"]
    if task == "explain" and re.search("举个例子|以.{1,30}为例|具体例子|例如[：:]", reply):
        return ["example_still_present"]
    return []
