"""China province & prefecture-level city directory, offline GPS reverse-lookup, and WGS-84 <-> GCJ-02 math."""

from __future__ import annotations

import math
from dataclasses import dataclass

from bird_gallery._china_regions_pinyin import CITY_ONLY_INITIALS, CITY_PINYIN_TABLE


@dataclass(slots=True, frozen=True)
class CityEntry:
    province: str       # Short canonical province, e.g. "北京", "广东", "云南", "内蒙古"
    city: str           # Prefecture-level city / autonomous prefecture / municipality district, e.g. "海淀区", "深圳市", "德宏州"
    lat: float          # WGS-84 latitude
    lng: float          # WGS-84 longitude
    ebird_prov_code: str = ""  # e.g. "CN-11", "CN-44", "HK"
    pinyin_initials: str = ""
    pinyin_full: str = ""


# eBird subnational1Code <-> Short canonical province name
EBIRD_CODE_TO_PROVINCE: dict[str, str] = {
    "CN-11": "北京",
    "CN-12": "天津",
    "CN-13": "河北",
    "CN-14": "山西",
    "CN-15": "内蒙古",
    "CN-21": "辽宁",
    "CN-22": "吉林",
    "CN-23": "黑龙江",
    "CN-31": "上海",
    "CN-32": "江苏",
    "CN-33": "浙江",
    "CN-34": "安徽",
    "CN-35": "福建",
    "CN-36": "江西",
    "CN-37": "山东",
    "CN-41": "河南",
    "CN-42": "湖北",
    "CN-43": "湖南",
    "CN-44": "广东",
    "CN-45": "广西",
    "CN-46": "海南",
    "CN-50": "重庆",
    "CN-51": "四川",
    "CN-52": "贵州",
    "CN-53": "云南",
    "CN-54": "西藏",
    "CN-61": "陕西",
    "CN-62": "甘肃",
    "CN-63": "青海",
    "CN-64": "宁夏",
    "CN-65": "新疆",
    "HK": "香港",
    "MO": "澳门",
    "TW": "台湾",
}

PROVINCE_TO_EBIRD_CODE: dict[str, str] = {v: k for k, v in EBIRD_CODE_TO_PROVINCE.items()}

# Full official display names for China's 5 autonomous regions
AUTONOMOUS_REGION_FULL_NAMES: dict[str, str] = {
    "内蒙古": "内蒙古自治区",
    "广西": "广西壮族自治区",
    "西藏": "西藏自治区",
    "宁夏": "宁夏回族自治区",
    "新疆": "新疆维吾尔自治区",
}


def format_province_display_name(province: str) -> str:
    """Return UI display name for a province (full official name for the 5 autonomous regions)."""
    canon = normalize_province_name(province)
    return AUTONOMOUS_REGION_FULL_NAMES.get(canon, canon)

# Complete 34 Provincial-level divisions -> Prefecture-level cities / districts with WGS-84 centers
_RAW_PROVINCE_CITIES: list[tuple[str, str, list[tuple[str, float, float]]]] = [
    ("北京", "CN-11", [
        ("海淀区", 39.9599, 116.2980), ("朝阳区", 39.9215, 116.4431), ("东城区", 39.9288, 116.4160),
        ("西城区", 39.9123, 116.3658), ("丰台区", 39.8585, 116.2869), ("石景山区", 39.9056, 116.2229),
        ("通州区", 39.9025, 116.6564), ("顺义区", 40.1303, 116.6545), ("昌平区", 40.2207, 116.2312),
        ("大兴区", 39.7269, 116.3414), ("房山区", 39.7479, 116.1433), ("门头沟区", 39.9404, 116.1014),
        ("怀柔区", 40.3160, 116.6319), ("平谷区", 40.1406, 117.1213), ("密云区", 40.3768, 116.8430),
        ("延庆区", 40.4567, 115.9749),
    ]),
    ("上海", "CN-31", [
        ("浦东新区", 31.2215, 121.5444), ("崇明区", 31.6228, 121.3976), ("奉贤区", 30.9179, 121.4741),
        ("金山区", 30.7416, 121.3416), ("松江区", 31.0322, 121.2277), ("青浦区", 31.1497, 121.1242),
        ("闵行区", 31.1128, 121.3817), ("嘉定区", 31.3747, 121.2655), ("宝山区", 31.4045, 121.4894),
        ("徐汇区", 31.1885, 121.4365), ("长宁区", 31.2204, 121.4246), ("静安区", 31.2288, 121.4482),
        ("普陀区", 31.2495, 121.3965), ("虹口区", 31.2646, 121.5051), ("杨浦区", 31.2595, 121.5260),
        ("黄浦区", 31.2317, 121.4844),
    ]),
    ("天津", "CN-12", [
        ("滨海新区", 39.0031, 117.6980), ("和平区", 39.1172, 117.2146), ("河西区", 39.0869, 117.2233),
        ("南开区", 39.1382, 117.1507), ("河东区", 39.1283, 117.2516), ("河北区", 39.1478, 117.1968),
        ("红桥区", 39.1672, 117.1515), ("东丽区", 39.0866, 117.3140), ("西青区", 39.1412, 117.0079),
        ("津南区", 38.9914, 117.3820), ("北辰区", 39.2219, 117.1324), ("武清区", 39.3842, 117.0444),
        ("宝坻区", 39.7176, 117.3098), ("宁河区", 39.3304, 117.8257), ("静海区", 38.9458, 116.9742),
        ("蓟州区", 40.0458, 117.4082),
    ]),
    ("重庆", "CN-50", [
        ("渝北区", 29.7181, 106.6309), ("沙坪坝区", 29.5411, 106.4569), ("南岸区", 29.5231, 106.5630),
        ("北碚区", 29.8057, 106.3961), ("巴南区", 29.3834, 106.5403), ("九龙坡区", 29.5023, 106.5106),
        ("江北区", 29.6063, 106.5743), ("渝中区", 29.5528, 106.5690), ("大渡口区", 29.4844, 106.4824),
        ("万州区", 30.8079, 108.4086), ("涪陵区", 29.7031, 107.3900), ("永川区", 29.3563, 105.9270),
        ("合川区", 29.9723, 106.2761), ("江津区", 29.2901, 106.2592), ("南川区", 29.1578, 107.0993),
        ("开州区", 31.1607, 108.3931), ("梁平区", 30.6720, 107.7997), ("城口县", 31.9476, 108.6650),
        ("巫山县", 31.0748, 109.8789), ("奉节县", 31.0185, 109.4640), ("秀山县", 28.4480, 108.9960),
    ]),
    ("河北", "CN-13", [
        ("石家庄市", 38.0428, 114.5149), ("唐山市", 39.6309, 118.1802), ("秦皇岛市", 39.9354, 119.6005),
        ("邯郸市", 36.6256, 114.5391), ("邢台市", 37.0706, 114.5048), ("保定市", 38.8740, 115.4646),
        ("张家口市", 40.7676, 114.8863), ("承德市", 40.9541, 117.9624), ("沧州市", 38.3045, 116.8388),
        ("廊坊市", 39.5380, 116.6838), ("衡水市", 37.7389, 115.6702),
    ]),
    ("山西", "CN-14", [
        ("太原市", 37.8706, 112.5489), ("大同市", 40.0768, 113.3001), ("阳泉市", 37.8567, 113.5805),
        ("长治市", 36.1954, 113.1163), ("晋城市", 35.4907, 112.8513), ("朔州市", 39.3316, 112.4329),
        ("晋中市", 37.6870, 112.7527), ("运城市", 35.0264, 111.0073), ("忻州市", 38.4167, 112.7342),
        ("临汾市", 36.0880, 111.5190), ("吕梁市", 37.5183, 111.1443),
    ]),
    ("内蒙古", "CN-15", [
        ("呼和浩特市", 40.8426, 111.7492), ("包头市", 40.6574, 109.8404), ("乌海市", 39.6550, 106.7942),
        ("赤峰市", 42.2578, 118.8869), ("通辽市", 43.6525, 122.2433), ("鄂尔多斯市", 39.6083, 109.7813),
        ("呼伦贝尔市", 49.2116, 119.7657), ("巴彦淖尔市", 40.7432, 107.3877), ("乌兰察布市", 40.9948, 113.1326),
        ("兴安盟", 46.0821, 122.0378), ("锡林郭勒盟", 43.9335, 116.0482), ("阿拉善盟", 38.8519, 105.7290),
    ]),
    ("辽宁", "CN-21", [
        ("沈阳市", 41.8057, 123.4315), ("大连市", 38.9140, 121.6147), ("鞍山市", 41.1085, 122.9946),
        ("抚顺市", 41.8809, 123.9572), ("本溪市", 41.2942, 123.7665), ("丹东市", 40.0005, 124.3547),
        ("锦州市", 41.0951, 121.1270), ("营口市", 40.6670, 122.2354), ("阜新市", 42.0216, 121.6703),
        ("辽阳市", 41.2673, 123.2374), ("盘锦市", 41.1199, 122.0707), ("铁岭市", 42.2230, 123.7262),
        ("朝阳市", 41.5737, 120.4504), ("葫芦岛市", 40.7110, 120.8369),
    ]),
    ("吉林", "CN-22", [
        ("长春市", 43.8171, 125.3235), ("吉林市", 43.8379, 126.5496), ("四平市", 43.1664, 124.3504),
        ("辽源市", 42.8879, 125.1435), ("通化市", 41.7284, 125.9397), ("白山市", 41.9425, 126.4236),
        ("松原市", 45.1418, 124.8251), ("白城市", 45.6196, 122.8390), ("延边朝鲜族自治州", 42.8913, 129.5089),
    ]),
    ("黑龙江", "CN-23", [
        ("哈尔滨市", 45.8038, 126.5350), ("齐齐哈尔市", 47.3543, 123.9182), ("鸡西市", 45.2951, 130.9693),
        ("鹤岗市", 47.3499, 130.2980), ("双鸭山市", 46.6469, 131.1596), ("大庆市", 46.5896, 125.1038),
        ("伊春市", 47.7275, 128.8407), ("佳木斯市", 46.7999, 130.3189), ("七台河市", 45.7713, 131.0031),
        ("牡丹江市", 44.5517, 129.6332), ("黑河市", 50.2451, 127.5283), ("绥化市", 46.6538, 126.9689),
        ("大兴安岭地区", 50.4110, 124.1214),
    ]),
    ("江苏", "CN-32", [
        ("南京市", 32.0603, 118.7969), ("无锡市", 31.4912, 120.3119), ("徐州市", 34.2048, 117.2841),
        ("常州市", 31.8112, 119.9741), ("苏州市", 31.2990, 120.5853), ("南通市", 31.9802, 120.8943),
        ("连云港市", 34.5965, 119.2213), ("淮安市", 33.6104, 119.0153), ("盐城市", 33.3474, 120.1636),
        ("扬州市", 32.3942, 119.4129), ("镇江市", 32.1878, 119.4258), ("泰州市", 32.4558, 119.9231),
        ("宿迁市", 33.9619, 118.2752),
    ]),
    ("浙江", "CN-33", [
        ("杭州市", 30.2741, 120.1551), ("宁波市", 29.8683, 121.5440), ("温州市", 27.9943, 120.6994),
        ("嘉兴市", 30.7461, 120.7555), ("湖州市", 30.8943, 120.0868), ("绍兴市", 30.0303, 120.5802),
        ("金华市", 29.0791, 119.6474), ("衢州市", 28.9701, 118.8595), ("舟山市", 29.9853, 122.2072),
        ("台州市", 28.6564, 121.4208), ("丽水市", 28.4676, 119.9228),
    ]),
    ("安徽", "CN-34", [
        ("合肥市", 31.8206, 117.2272), ("芜湖市", 31.3529, 118.4331), ("蚌埠市", 32.9163, 117.3897),
        ("淮南市", 32.6255, 116.9999), ("马鞍山市", 31.6705, 118.5067), ("淮北市", 33.9558, 116.7983),
        ("铜陵市", 30.9454, 117.8121), ("安庆市", 30.5435, 117.0636), ("黄山市", 29.7147, 118.3375),
        ("滁州市", 32.3016, 118.3171), ("阜阳市", 32.8901, 115.8142), ("宿州市", 33.6461, 116.9639),
        ("六安市", 31.7359, 116.5197), ("亳州市", 33.8446, 115.7787), ("池州市", 30.6648, 117.4916),
        ("宣城市", 30.9407, 118.7588),
    ]),
    ("福建", "CN-35", [
        ("福州市", 26.0745, 119.2965), ("厦门市", 24.4798, 118.0894), ("莆田市", 25.4541, 119.0078),
        ("三明市", 26.2634, 117.6387), ("泉州市", 24.8741, 118.6757), ("漳州市", 24.5130, 117.6471),
        ("南平市", 27.3318, 118.1204), ("龙岩市", 25.0751, 117.0175), ("宁德市", 26.6657, 119.5479),
    ]),
    ("江西", "CN-36", [
        ("南昌市", 28.6829, 115.8582), ("景德镇市", 29.2688, 117.1784), ("萍乡市", 27.6229, 113.8547),
        ("九江市", 29.7051, 116.0019), ("新余市", 27.8178, 114.9174), ("鹰潭市", 28.2602, 117.0692),
        ("赣州市", 25.8318, 114.9350), ("吉安市", 27.1130, 114.9929), ("宜春市", 27.8156, 114.4168),
        ("抚州市", 27.9492, 116.3582), ("上饶市", 28.4549, 117.9434),
    ]),
    ("山东", "CN-37", [
        ("济南市", 36.6512, 117.1201), ("青岛市", 36.0671, 120.3826), ("淄博市", 36.8135, 118.0549),
        ("枣庄市", 34.8105, 117.3237), ("东营市", 37.4348, 118.6748), ("烟台市", 37.4638, 121.4479),
        ("潍坊市", 36.7069, 119.1618), ("济宁市", 35.4149, 116.5872), ("泰安市", 36.2003, 117.0876),
        ("威海市", 37.5131, 122.1204), ("日照市", 35.4164, 119.5269), ("临沂市", 35.1047, 118.3564),
        ("德州市", 37.4341, 116.3575), ("聊城市", 36.4567, 115.9854), ("滨州市", 37.3820, 117.9707),
        ("菏泽市", 35.2338, 115.4807),
    ]),
    ("河南", "CN-41", [
        ("郑州市", 34.7466, 113.6253), ("开封市", 34.7972, 114.3076), ("洛阳市", 34.6197, 112.4540),
        ("平顶山市", 33.7662, 113.1928), ("安阳市", 36.0979, 114.3924), ("鹤壁市", 35.7472, 114.2973),
        ("新乡市", 35.3030, 113.9268), ("焦作市", 35.2159, 113.2418), ("濮阳市", 35.7621, 115.0293),
        ("许昌市", 34.0355, 113.8526), ("漯河市", 33.5814, 114.0165), ("三门峡市", 34.7724, 111.2003),
        ("南阳市", 32.9907, 112.5283), ("商丘市", 34.4142, 115.6564), ("信阳市", 32.1470, 114.0913),
        ("周口市", 33.6261, 114.6969), ("驻马店市", 33.0115, 114.0223), ("济源市", 35.0671, 112.6027),
    ]),
    ("湖北", "CN-42", [
        ("武汉市", 30.5928, 114.3055), ("黄石市", 30.2000, 115.0385), ("十堰市", 32.6294, 110.7980),
        ("宜昌市", 30.6920, 111.2865), ("襄阳市", 32.0090, 112.1224), ("鄂州市", 30.3919, 114.8948),
        ("荆门市", 31.0354, 112.1994), ("孝感市", 30.9246, 113.9169), ("荆州市", 30.3352, 112.2397),
        ("黄冈市", 30.4539, 114.8723), ("咸宁市", 29.8414, 114.3225), ("随州市", 31.6902, 113.3825),
        ("恩施土家族苗族自治州", 30.2722, 109.4882), ("仙桃市", 30.3625, 113.4540), ("潜江市", 30.4015, 112.8992),
        ("天门市", 30.6634, 113.1661), ("神农架林区", 31.7444, 110.6758),
    ]),
    ("湖南", "CN-43", [
        ("长沙市", 28.2282, 112.9388), ("株洲市", 27.8278, 113.1338), ("湘潭市", 27.8297, 112.9441),
        ("衡阳市", 26.8932, 112.5719), ("邵阳市", 27.2389, 111.4677), ("岳阳市", 29.3571, 113.1289),
        ("常德市", 29.0317, 111.6985), ("张家界市", 29.1171, 110.4792), ("益阳市", 28.5539, 112.3552),
        ("郴州市", 25.7705, 113.0147), ("永州市", 26.4204, 111.6134), ("怀化市", 27.5550, 109.9985),
        ("娄底市", 27.7000, 111.9946), ("湘西土家族苗族自治州", 28.3119, 109.7389),
    ]),
    ("广东", "CN-44", [
        ("广州市", 23.1291, 113.2644), ("深圳市", 22.5431, 114.0579), ("珠海市", 22.2710, 113.5767),
        ("汕头市", 23.3541, 116.6820), ("佛山市", 23.0215, 113.1214), ("韶关市", 24.8104, 113.5975),
        ("湛江市", 21.2707, 110.3594), ("肇庆市", 23.0472, 112.4651), ("江门市", 22.5787, 113.0819),
        ("茂名市", 21.6630, 110.9255), ("惠州市", 23.1118, 114.4162), ("梅州市", 24.2886, 116.1222),
        ("汕尾市", 22.7862, 115.3753), ("河源市", 23.7435, 114.7004), ("阳江市", 21.8579, 111.9822),
        ("清远市", 23.6818, 113.0560), ("东莞市", 23.0207, 113.7518), ("中山市", 22.5176, 113.3928),
        ("潮州市", 23.6569, 116.6226), ("揭阳市", 23.5499, 116.3728), ("云浮市", 22.9151, 112.0445),
    ]),
    ("广西", "CN-45", [
        ("南宁市", 22.8170, 108.3665), ("柳州市", 24.3264, 109.4281), ("桂林市", 25.2736, 110.2902),
        ("梧州市", 23.4769, 111.2791), ("北海市", 21.4813, 109.1199), ("防城港市", 21.6869, 108.3547),
        ("钦州市", 21.9797, 108.6545), ("贵港市", 23.1115, 109.5989), ("玉林市", 22.6364, 110.1810),
        ("百色市", 23.9022, 106.6184), ("贺州市", 24.4036, 111.5668), ("河池市", 24.6929, 108.0853),
        ("来宾市", 23.7503, 109.2215), ("崇左市", 22.3773, 107.3649),
    ]),
    ("海南", "CN-46", [
        ("海口市", 20.0440, 110.1999), ("三亚市", 18.2528, 109.5120), ("三沙市", 16.8339, 112.3387),
        ("儋州市", 19.5210, 109.5807), ("文昌市", 19.5433, 110.7977), ("琼海市", 19.2584, 110.4746),
        ("万宁市", 18.7953, 110.3910), ("五指山市", 18.7751, 109.5170), ("东方市", 19.0953, 108.6518),
        ("陵水黎族自治县", 18.5059, 110.0372), ("乐东黎族自治县", 18.7499, 109.1732), ("昌江黎族自治县", 19.2980, 109.0556),
        ("白沙黎族自治县", 19.2255, 109.4516), ("琼中黎族苗族自治县", 19.0333, 109.8384),
    ]),
    ("四川", "CN-51", [
        ("成都市", 30.5728, 104.0668), ("自贡市", 29.3390, 104.7784), ("攀枝花市", 26.5823, 101.7186),
        ("泸州市", 28.8718, 105.4423), ("德阳市", 31.1269, 104.3979), ("绵阳市", 31.4675, 104.6791),
        ("广元市", 32.4354, 105.8434), ("遂宁市", 30.5329, 105.5929), ("内江市", 29.5802, 105.0584),
        ("乐山市", 29.5521, 103.7656), ("南充市", 30.8378, 106.1107), ("眉山市", 30.0754, 103.8485),
        ("宜宾市", 28.7518, 104.6434), ("广安市", 30.4560, 106.6334), ("达州市", 31.2096, 107.4680),
        ("雅安市", 29.9805, 103.0133), ("巴中市", 31.8672, 106.7475), ("资阳市", 30.1289, 104.6276),
        ("阿坝藏族羌族自治州", 31.8994, 102.2246), ("甘孜藏族自治州", 30.0495, 101.9623), ("凉山彝族自治州", 27.8816, 102.2673),
    ]),
    ("贵州", "CN-52", [
        ("贵阳市", 26.6470, 106.6302), ("六盘水市", 26.5927, 104.8304), ("遵义市", 27.7257, 106.9274),
        ("安顺市", 26.2531, 105.9476), ("毕节市", 27.2985, 105.2917), ("铜仁市", 27.7315, 109.1896),
        ("黔西南布依族苗族自治州", 25.0879, 104.9064), ("黔东南苗族侗族自治州", 26.5836, 107.9829),
        ("黔南布依族苗族自治州", 26.2545, 107.5221),
    ]),
    ("云南", "CN-53", [
        ("昆明市", 24.8801, 102.8329), ("曲靖市", 25.4900, 103.7962), ("玉溪市", 24.3520, 102.5465),
        ("保山市", 25.1120, 99.1618), ("昭通市", 27.3383, 103.7175), ("丽江市", 26.8550, 100.2278),
        ("普洱市", 22.8251, 100.9665), ("临沧市", 23.8843, 100.0888), ("楚雄彝族自治州", 25.0455, 101.5280),
        ("红河哈尼族彝族自治州", 23.3631, 103.3748), ("文山壮族苗族自治州", 23.3985, 104.2150),
        ("西双版纳傣族自治州", 22.0088, 100.7972), ("大理白族自治州", 25.6065, 100.2676),
        ("德宏傣族景颇族自治州", 24.4323, 98.5849), ("怒江傈僳族自治州", 25.8176, 98.8567),
        ("迪庆藏族自治州", 27.8189, 99.7022),
    ]),
    ("西藏", "CN-54", [
        ("拉萨市", 29.6525, 91.1721), ("日喀则市", 29.2669, 88.8806), ("昌都市", 31.1410, 97.1720),
        ("林芝市", 29.6491, 94.3615), ("山南市", 29.2371, 91.7731), ("那曲市", 31.4762, 92.0512),
        ("阿里地区", 32.5010, 80.1058),
    ]),
    ("陕西", "CN-61", [
        ("西安市", 34.3416, 108.9398), ("铜川市", 34.8967, 108.9452), ("宝鸡市", 34.3616, 107.2375),
        ("咸阳市", 34.3296, 108.7090), ("渭南市", 34.4994, 109.5102), ("延安市", 36.5854, 109.4898),
        ("汉中市", 33.0675, 107.0238), ("榆林市", 38.2852, 109.7346), ("安康市", 32.6849, 109.0293),
        ("商洛市", 33.8704, 109.9404),
    ]),
    ("甘肃", "CN-62", [
        ("兰州市", 36.0611, 103.8343), ("嘉峪关市", 39.7731, 98.2892), ("金昌市", 38.5201, 102.1880),
        ("白银市", 36.5448, 104.1376), ("天水市", 34.5809, 105.7249), ("武威市", 37.9283, 102.6380),
        ("张掖市", 38.9259, 100.4498), ("平凉市", 35.5427, 106.6651), ("酒泉市", 39.7325, 98.4944),
        ("庆阳市", 35.7091, 107.6436), ("定西市", 35.5807, 104.6263), ("陇南市", 33.4008, 104.9221),
        ("临夏回族自治州", 35.6012, 103.2105), ("甘南藏族自治州", 34.9833, 102.9113),
    ]),
    ("青海", "CN-63", [
        ("西宁市", 36.6171, 101.7782), ("海东市", 36.5022, 102.1043), ("海北藏族自治州", 36.9543, 100.9010),
        ("黄南藏族自治州", 35.5196, 102.0152), ("海南藏族自治州", 36.2865, 100.6204),
        ("果洛藏族自治州", 34.4716, 100.2450), ("玉树藏族自治州", 33.0052, 97.0066),
        ("海西蒙古族藏族自治州", 37.3771, 97.3698),
    ]),
    ("宁夏", "CN-64", [
        ("银川市", 38.4872, 106.2309), ("石嘴山市", 38.9841, 106.3842), ("吴忠市", 37.9975, 106.1982),
        ("固原市", 36.0159, 106.2426), ("中卫市", 37.5003, 105.1967),
    ]),
    ("新疆", "CN-65", [
        ("乌鲁木齐市", 43.8256, 87.6168), ("克拉玛依市", 45.5799, 84.8892), ("吐鲁番市", 42.9513, 89.1897),
        ("哈密市", 42.8185, 93.5149), ("昌吉回族自治州", 44.0112, 87.3082), ("博尔塔拉蒙古自治州", 44.9060, 82.0663),
        ("巴音郭楞蒙古自治州", 41.7641, 86.1453), ("阿克苏地区", 41.1688, 80.2606),
        ("克孜勒苏柯尔克孜自治州", 39.7146, 76.1683), ("喀什地区", 39.4704, 75.9898), ("和田地区", 37.1142, 79.9222),
        ("伊犁哈萨克自治州", 43.9169, 81.3241), ("塔城地区", 46.7453, 82.9803), ("阿勒泰地区", 47.8449, 88.1413),
        ("石河子市", 44.3065, 86.0804),
    ]),
    ("香港", "HK", [
        ("元朗区", 22.4445, 114.0222), ("北区", 22.4947, 114.1381), ("大埔区", 22.4508, 114.1642),
        ("西贡区", 22.3814, 114.2705), ("沙田区", 22.3872, 114.1953), ("离岛区", 22.2611, 113.9461),
        ("荃湾区", 22.3688, 114.1136), ("屯门区", 22.3916, 113.9771), ("九龙城区", 22.3282, 114.1916),
        ("中西区", 22.2867, 114.1550), ("南区", 22.2472, 114.1588),
    ]),
    ("澳门", "MO", [
        ("路氹城", 22.1445, 113.5625), ("澳门半岛", 22.1987, 113.5439), ("路环岛", 22.1242, 113.5614),
    ]),
    ("台湾", "TW", [
        ("台北市", 25.0330, 121.5654), ("新北市", 25.0120, 121.4657), ("桃园市", 24.9936, 121.3010),
        ("台中市", 24.1477, 120.6736), ("台南市", 22.9997, 120.2270), ("高雄市", 22.6273, 120.3014),
        ("基隆市", 25.1276, 121.7392), ("新竹市", 24.8138, 120.9675), ("宜兰县", 24.7021, 121.7378),
        ("苗栗县", 24.5602, 120.8214), ("彰化县", 24.0518, 120.5161), ("南投县", 23.9610, 120.9719),
        ("云林县", 23.7092, 120.4313), ("嘉义县", 23.4518, 120.2555), ("屏东县", 22.5520, 120.5488),
        ("台东县", 22.7583, 121.1444), ("花莲县", 23.9872, 121.6016), ("澎湖县", 23.5711, 119.5793),
        ("金门县", 24.4494, 118.3767), ("连江县", 26.1605, 119.9517),
    ]),
]

# Build lookup structures once at import time
ALL_PROVINCES: list[str] = []
CITIES_BY_PROVINCE: dict[str, list[CityEntry]] = {}
ALL_CITIES: list[CityEntry] = []
_PROVINCE_ALIASES: dict[str, str] = {}
_CITY_SHORT_ALIASES: list[tuple[str, CityEntry]] = []

_STRIP_CITY_SUFFIXES = (
    "土家族苗族自治州", "布依族苗族自治州", "哈尼族彝族自治州", "傣族景颇族自治州",
    "蒙古族藏族自治州", "壮族苗族自治州", "苗族侗族自治州", "藏族羌族自治州",
    "柯尔克孜自治州", "朝鲜族自治州", "哈萨克自治州", "黎族苗族自治县", "傈僳族自治州",
    "傣族自治州", "白族自治州", "彝族自治州", "藏族自治州", "回族自治州",
    "蒙古自治州", "黎族自治县", "自治州", "自治县", "地区", "林区", "新区", "市", "盟",
)

for _prov, _ebird_code, _cities in _RAW_PROVINCE_CITIES:
    ALL_PROVINCES.append(_prov)
    _PROVINCE_ALIASES[_prov] = _prov
    for _suf in ("省", "市", "自治区", "壮族自治区", "回族自治区", "维吾尔自治区", "特别行政区"):
        _PROVINCE_ALIASES[f"{_prov}{_suf}"] = _prov

    _prov_list: list[CityEntry] = []
    for _cname, _lat, _lng in _cities:
        _py_key = f"{_prov}{_cname}"
        _cached_py = CITY_PINYIN_TABLE.get(_py_key)
        if _cached_py is not None:
            _ini, _full = _cached_py
        else:
            from bird_gallery.taxonomy import compute_pinyin_fields

            _ini, _full = compute_pinyin_fields(_py_key)
        _entry = CityEntry(
            province=_prov,
            city=_cname,
            lat=_lat,
            lng=_lng,
            ebird_prov_code=_ebird_code,
            pinyin_initials=_ini,
            pinyin_full=_full,
        )
        _prov_list.append(_entry)
        ALL_CITIES.append(_entry)
        _CITY_SHORT_ALIASES.append((_cname, _entry))
        for _csuf in _STRIP_CITY_SUFFIXES:
            if _cname.endswith(_csuf) and len(_cname) - len(_csuf) >= 2:
                _short = _cname[: -len(_csuf)]
                _CITY_SHORT_ALIASES.append((_short, _entry))
                break
    CITIES_BY_PROVINCE[_prov] = _prov_list

# Sort longer city aliases first so "恩施土家族苗族自治州" matches before "恩施"
_CITY_SHORT_ALIASES.sort(key=lambda x: len(x[0]), reverse=True)


def normalize_province_name(raw: str) -> str:
    """Normalize '广东省', '广东', 'CN-44', or '中国香港' to canonical short province ('广东', '香港')."""
    s = raw.strip()
    if not s:
        return ""
    up = s.upper()
    if up in EBIRD_CODE_TO_PROVINCE:
        return EBIRD_CODE_TO_PROVINCE[up]
    if s.startswith("中国") and len(s) > 2:
        s = s[2:]
    if s in _PROVINCE_ALIASES:
        return _PROVINCE_ALIASES[s]
    for alias, canon in _PROVINCE_ALIASES.items():
        if s.startswith(alias):
            return canon
    return s


def list_provinces() -> list[str]:
    return list(ALL_PROVINCES)


def list_cities(province: str) -> list[CityEntry]:
    prov = normalize_province_name(province)
    return list(CITIES_BY_PROVINCE.get(prov, []))


def _strip_single_admin_suffix(name: str) -> str:
    """Strip at most one trailing Chinese administrative suffix ('市'/'区'/'县'/'州'/'盟') while keeping >=2 chars."""
    s = name.strip()
    if len(s) >= 3 and s[-1] in ("市", "区", "县", "州", "盟"):
        return s[:-1]
    return s


def get_city_entry(province: str, city: str) -> CityEntry | None:
    prov = normalize_province_name(province)
    c_clean = city.strip()
    if not c_clean:
        return None
    candidates = CITIES_BY_PROVINCE.get(prov, ALL_CITIES)
    for entry in candidates:
        stem = _strip_single_admin_suffix(entry.city)
        if entry.city == c_clean or entry.city.startswith(c_clean) or (len(stem) >= 2 and c_clean.startswith(stem)):
            return entry
    return None


def get_province_center(province: str) -> tuple[float, float] | None:
    cities = list_cities(province)
    if not cities:
        return None
    return cities[0].lat, cities[0].lng


def search_cities(keyword: str, limit: int = 20, *, province: str = "") -> list[CityEntry]:
    """Search prefecture cities/districts by Chinese name or Pinyin initials (e.g. 'sz', 'yc', '德宏')."""
    kw = keyword.strip().lower()
    if not kw:
        return []
    prov_norm = normalize_province_name(province) if province else ""
    pool = CITIES_BY_PROVINCE.get(prov_norm, []) if prov_norm else ALL_CITIES
    scored: list[tuple[int, CityEntry]] = []
    for entry in pool:
        label = f"{entry.province}·{entry.city}".lower()
        c_low = entry.city.lower()
        c_ini = CITY_ONLY_INITIALS.get(entry.city, "")
        if not c_ini:
            from bird_gallery.taxonomy import compute_pinyin_fields

            c_ini, _ = compute_pinyin_fields(entry.city)
        if kw == c_low or kw == label or kw == c_ini:
            scored.append((0, entry))
        elif c_low.startswith(kw) or c_ini.startswith(kw) or entry.pinyin_initials.startswith(kw):
            scored.append((1, entry))
        elif kw in label or (len(kw) >= 2 and kw in entry.pinyin_full):
            scored.append((2, entry))
    scored.sort(key=lambda x: (x[0], x[1].province, x[1].city))
    return [x[1] for x in scored[:limit]]


def _approx_dist_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def infer_province_city(
    lat: float | None = None,
    lng: float | None = None,
    *,
    subnational1_code: str = "",
    text_hint: str = "",
) -> tuple[str, str]:
    """Infer `(province, city)` offline from GPS coordinates, eBird province code, and/or spot name text."""
    known_prov = normalize_province_name(subnational1_code) if subnational1_code else ""

    # 1. Try explicit province/city mentions in text_hint (e.g. "广东·深圳·深圳湾公园" or "云南盈江")
    hint = text_hint.strip()
    matched_city_from_text: CityEntry | None = None
    if hint:
        if not known_prov:
            for prov in ALL_PROVINCES:
                if prov in hint:
                    known_prov = prov
                    break
        for short_alias, entry in _CITY_SHORT_ALIASES:
            if short_alias in hint:
                if not known_prov or entry.province == known_prov:
                    matched_city_from_text = entry
                    break

    if matched_city_from_text is not None:
        return matched_city_from_text.province, matched_city_from_text.city

    # 2. If GPS coordinates are available and inside/near China, match nearest prefecture city/district
    if lat is not None and lng is not None and (3.5 <= lat <= 54.0 and 73.0 <= lng <= 135.5):
        pool = CITIES_BY_PROVINCE.get(known_prov) if (known_prov and known_prov in CITIES_BY_PROVINCE) else ALL_CITIES
        best_entry: CityEntry | None = None
        best_dist = 1e9
        for entry in pool:
            d = _approx_dist_km(lat, lng, entry.lat, entry.lng)
            if d < best_dist:
                best_dist = d
                best_entry = entry
        # Accept nearest city if within 380 km (covers even large western prefectures like 巴州/那曲/酒泉)
        if best_entry is not None and best_dist <= 380.0:
            return best_entry.province, best_entry.city

    return known_prov, ""


def format_province_city(province: str, city: str) -> str:
    """Format canonical `(province, city)` into e.g. '广东·深圳市' or '北京·海淀区'."""
    p = normalize_province_name(province)
    c = city.strip()
    if p and c:
        if c.startswith(p):
            return c
        return f"{p}·{c}"
    return p or c


# ==================== WGS-84 <-> GCJ-02 Coordinate Conversion ====================
# Camera EXIF GPS & eBird Hotspots use WGS-84.
# Mainland China street/hybrid tiles (Gaode/AutoNavi) use GCJ-02.
# Converting under the hood ensures zero 300-600m offset when viewing or picking points!

_KRASOVSKY_A = 6378245.0
_KRASOVSKY_EE = 0.00669342162296594323


def _out_of_gcj02_bounds(lat: float, lng: float) -> bool:
    """Return True if coordinates are outside the GCJ-02 offset region (overseas or Taiwan)."""
    if not (0.8293 <= lat <= 55.8271 and 72.004 <= lng <= 137.8347):
        return True
    # Taiwan Island & Penghu use unshifted WGS-84 even on Chinese tile providers
    if 21.75 <= lat <= 25.40 and 119.30 <= lng <= 122.15:
        return True
    return False


def _transform_lat(x: float, y: float) -> float:
    ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(y * math.pi) + 40.0 * math.sin(y / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (160.0 * math.sin(y / 12.0 * math.pi) + 320.0 * math.sin(y * math.pi / 30.0)) * 2.0 / 3.0
    return ret


def _transform_lng(x: float, y: float) -> float:
    ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(x * math.pi) + 40.0 * math.sin(x / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (150.0 * math.sin(x / 12.0 * math.pi) + 300.0 * math.sin(x / 30.0 * math.pi)) * 2.0 / 3.0
    return ret


def _gcj_delta(lat: float, lng: float) -> tuple[float, float]:
    dlat = _transform_lat(lng - 105.0, lat - 35.0)
    dlng = _transform_lng(lng - 105.0, lat - 35.0)
    rad_lat = lat / 180.0 * math.pi
    magic = math.sin(rad_lat)
    magic = 1.0 - _KRASOVSKY_EE * magic * magic
    sqrt_magic = math.sqrt(magic)
    dlat = (dlat * 180.0) / ((_KRASOVSKY_A * (1.0 - _KRASOVSKY_EE)) / (magic * sqrt_magic) * math.pi)
    dlng = (dlng * 180.0) / (_KRASOVSKY_A / sqrt_magic * math.cos(rad_lat) * math.pi)
    return dlat, dlng


def wgs84_to_gcj02(lat: float, lng: float) -> tuple[float, float]:
    """Convert standard WGS-84 coordinates to GCJ-02 (for rendering on Chinese tile maps)."""
    if _out_of_gcj02_bounds(lat, lng):
        return lat, lng
    dlat, dlng = _gcj_delta(lat, lng)
    return lat + dlat, lng + dlng


def gcj02_to_wgs84(gcj_lat: float, gcj_lng: float) -> tuple[float, float]:
    """Exact fixed-point inversion (<0.01m error) from GCJ-02 map click back to standard WGS-84."""
    if _out_of_gcj02_bounds(gcj_lat, gcj_lng):
        return gcj_lat, gcj_lng
    wgs_lat, wgs_lng = gcj_lat, gcj_lng
    for _ in range(5):
        dlat, dlng = _gcj_delta(wgs_lat, wgs_lng)
        wgs_lat = gcj_lat - dlat
        wgs_lng = gcj_lng - dlng
    return wgs_lat, wgs_lng
