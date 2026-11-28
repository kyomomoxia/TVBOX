// 腾讯视频 TVBox 规则 v2 (BUILD 2026-11-19g)
// 由 Node.js spider ~/workspace/your_files/tencent_v2.js (BUILD 2026-11-15b) 格式转换而来，
// 核心逻辑（desc/角标/筛选/详情分源/搜索过滤/VIP 判断）与 v2 完全一致，只做格式转换。
// v2 是 Node.js Fastify 插件格式，需服务器运行；本规则是 TVBox js1 规则，直接在 TVBox App 里加载。
// v2e 新增（2026-11-19）：详情页每集标题后加付费徽章 [VIP] / [SVIP] / [点映礼] / [限免]，
//   数据来自腾讯网页 load_playsource_list_info 接口（markLabel.tag_2.text），不走任何自有服务器。
// 分类（v2 顺序）：全部&电视剧&电影&综艺&动漫&少儿&纪录片&腾讯短剧；筛选配置从 v2 的 filterObj 原样提取。
// v2f 新增（2026-11-19）：首位新增"全部"分类（与爱奇艺/优酷一致），用电视剧频道 100113
//   作默认内容源（腾讯无已验证的"全部" channel_id，不发明）；筛选复用电视剧组。
// v2g 新增（2026-11-19）：新增"少儿"（child，channel_id 100150）与"纪录片"（doco，
//   channel_id 100105），channel_id 取自腾讯官网 v.qq.com 页面源码；筛选复用电视剧组。
// 一级：POST getMVLPage（channel_id：电视剧 100113 / 电影 100173 / 综艺 100109 / 动漫 100119 /
//   短剧 120188），解析 poster_card；desc=集数·类型（≤11 字符），角标有评分显 X.X分、无评分显年份。
//   分页：getMVLPage 靠 page_context 链式翻页，规则内无跨页缓存，故第 N 页在一次调用内从第 1 页
//   顺序链式请求到第 N 页（N 个请求），保证翻页不重复。
// 二级：float_vinfo2 + batch(union tid=1804)；剧集标题去剧名（第X集），综艺按类型分源
//   （正片/先导片/加更/超长/纯享/预告/其他），单集电影显"正片"且备注用 rec（评分/宣传语），
//   外站节目提示"本站暂无正片"。类型不过滤"院线"。
// 搜索：POST MbSearch，备注取 subTitle，过滤外站节目（playSites 无 qq 的不显示）。
// 播放：v2 的 _play 调本地解析服务 127.0.0.1:3000（仅服务器版可用）；本规则 lazy 返回
//   {parse:0, url:播放页, jx:1, danmaku:127.0.0.1:9978 弹幕代理}，走 TVBox 自身解析器（jx）。
//   v2b 曾用 {parse:1}，用户真机反馈无法调用解析；v2c 改用爱奇艺/优酷/芒果已验证的 parse:0+jx:1 写法。
// v2b 修复（用户真机反馈 2026-11-15）：线路名改中文（qq→正片等）；先导片独立成线；
//   分组加标题关键词兜底（type 为空时按 纯享/加更/预告/花絮/特辑 分线）；预告片标题清理
//   （"《剧名》预告片_NN"→"第N集预告"）；单集电影备注用 json.rec；类型恢复"院线"。
// v2c 修复（用户真机反馈 2026-11-15）：lazy 由 {parse:1} 改为 {parse:0, jx:1}（爱奇艺/优酷/
//   芒果已验证写法，修复无法调用解析器的问题）；补 danmaku 字段（127.0.0.1:9978 弹幕代理，
//   与爱奇艺/优酷同格式）。play_parse:true 保留（其余三家同样保留）。
// 注意：本文件的一级/二级/搜索是 JSON.stringify 生成的 js: 字符串，改动请改 /home/hatch/workspace/tencent-rule-build 源码后重建，
//   不要手改转义后的字符串（参考爱奇艺 v2k 教训：正则抽取会丢反斜杠）。
var rule = {
    title: '腾讯视频[官]',
    host: 'https://v.qq.com',
    homeUrl: '',
    detailUrl: 'https://node.video.qq.com/x/api/float_vinfo2?cid=fyid',
    searchUrl: 'https://pbaccess.video.qq.com/trpc.videosearch.mobile_search.MultiTerminalSearch/MbSearch?vplatform=2&wd=**&page=fypage',
    searchable: 2,
    quickSearch: 1,
    multi: 1,
    filterable: 1,
    filter: {
        "all": [
            {
                "key": "sort",
                "name": "排序",
                "value": [
                    {
                        "n": "最热",
                        "v": "75"
                    },
                    {
                        "n": "最新上架",
                        "v": "79"
                    },
                    {
                        "n": "高分好评",
                        "v": "85"
                    }
                ]
            },
            {
                "key": "itype",
                "name": "类型",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "爱情",
                        "v": "1"
                    },
                    {
                        "n": "都市",
                        "v": "2"
                    },
                    {
                        "n": "青春",
                        "v": "3"
                    },
                    {
                        "n": "奇幻",
                        "v": "4"
                    },
                    {
                        "n": "武侠",
                        "v": "5"
                    },
                    {
                        "n": "古装",
                        "v": "6"
                    },
                    {
                        "n": "科幻",
                        "v": "7"
                    },
                    {
                        "n": "传奇",
                        "v": "10"
                    }
                ]
            },
            {
                "key": "iarea",
                "name": "地区",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "内地",
                        "v": "0"
                    },
                    {
                        "n": "中国香港",
                        "v": "14"
                    },
                    {
                        "n": "中国台湾",
                        "v": "4"
                    },
                    {
                        "n": "美国",
                        "v": "8"
                    },
                    {
                        "n": "韩国",
                        "v": "5"
                    },
                    {
                        "n": "日本",
                        "v": "10"
                    },
                    {
                        "n": "英国",
                        "v": "1"
                    }
                ]
            },
            {
                "key": "iyear",
                "name": "年代",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "2026",
                        "v": "2026"
                    },
                    {
                        "n": "2025",
                        "v": "2025"
                    },
                    {
                        "n": "2024",
                        "v": "2"
                    },
                    {
                        "n": "2023",
                        "v": "3"
                    },
                    {
                        "n": "2022",
                        "v": "4"
                    },
                    {
                        "n": "2021",
                        "v": "5"
                    },
                    {
                        "n": "2020-2016",
                        "v": "6"
                    },
                    {
                        "n": "2015-2011",
                        "v": "7"
                    }
                ]
            },
            {
                "key": "ipay",
                "name": "资费",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "免费",
                        "v": "1"
                    },
                    {
                        "n": "限免",
                        "v": "2"
                    },
                    {
                        "n": "会员",
                        "v": "3"
                    }
                ]
            }
        ],
        "child": [
            {
                "key": "sort",
                "name": "排序",
                "value": [
                    {
                        "n": "最热",
                        "v": "75"
                    },
                    {
                        "n": "最新上架",
                        "v": "79"
                    },
                    {
                        "n": "高分好评",
                        "v": "85"
                    }
                ]
            },
            {
                "key": "itype",
                "name": "类型",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "爱情",
                        "v": "1"
                    },
                    {
                        "n": "都市",
                        "v": "2"
                    },
                    {
                        "n": "青春",
                        "v": "3"
                    },
                    {
                        "n": "奇幻",
                        "v": "4"
                    },
                    {
                        "n": "武侠",
                        "v": "5"
                    },
                    {
                        "n": "古装",
                        "v": "6"
                    },
                    {
                        "n": "科幻",
                        "v": "7"
                    },
                    {
                        "n": "传奇",
                        "v": "10"
                    }
                ]
            },
            {
                "key": "iarea",
                "name": "地区",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "内地",
                        "v": "0"
                    },
                    {
                        "n": "中国香港",
                        "v": "14"
                    },
                    {
                        "n": "中国台湾",
                        "v": "4"
                    },
                    {
                        "n": "美国",
                        "v": "8"
                    },
                    {
                        "n": "韩国",
                        "v": "5"
                    },
                    {
                        "n": "日本",
                        "v": "10"
                    },
                    {
                        "n": "英国",
                        "v": "1"
                    }
                ]
            },
            {
                "key": "iyear",
                "name": "年代",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "2026",
                        "v": "2026"
                    },
                    {
                        "n": "2025",
                        "v": "2025"
                    },
                    {
                        "n": "2024",
                        "v": "2"
                    },
                    {
                        "n": "2023",
                        "v": "3"
                    },
                    {
                        "n": "2022",
                        "v": "4"
                    },
                    {
                        "n": "2021",
                        "v": "5"
                    },
                    {
                        "n": "2020-2016",
                        "v": "6"
                    },
                    {
                        "n": "2015-2011",
                        "v": "7"
                    }
                ]
            },
            {
                "key": "ipay",
                "name": "资费",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "免费",
                        "v": "1"
                    },
                    {
                        "n": "限免",
                        "v": "2"
                    },
                    {
                        "n": "会员",
                        "v": "3"
                    }
                ]
            }
        ],
        "doco": [
            {
                "key": "sort",
                "name": "排序",
                "value": [
                    {
                        "n": "最热",
                        "v": "75"
                    },
                    {
                        "n": "最新上架",
                        "v": "79"
                    },
                    {
                        "n": "高分好评",
                        "v": "85"
                    }
                ]
            },
            {
                "key": "itype",
                "name": "类型",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "爱情",
                        "v": "1"
                    },
                    {
                        "n": "都市",
                        "v": "2"
                    },
                    {
                        "n": "青春",
                        "v": "3"
                    },
                    {
                        "n": "奇幻",
                        "v": "4"
                    },
                    {
                        "n": "武侠",
                        "v": "5"
                    },
                    {
                        "n": "古装",
                        "v": "6"
                    },
                    {
                        "n": "科幻",
                        "v": "7"
                    },
                    {
                        "n": "传奇",
                        "v": "10"
                    }
                ]
            },
            {
                "key": "iarea",
                "name": "地区",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "内地",
                        "v": "0"
                    },
                    {
                        "n": "中国香港",
                        "v": "14"
                    },
                    {
                        "n": "中国台湾",
                        "v": "4"
                    },
                    {
                        "n": "美国",
                        "v": "8"
                    },
                    {
                        "n": "韩国",
                        "v": "5"
                    },
                    {
                        "n": "日本",
                        "v": "10"
                    },
                    {
                        "n": "英国",
                        "v": "1"
                    }
                ]
            },
            {
                "key": "iyear",
                "name": "年代",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "2026",
                        "v": "2026"
                    },
                    {
                        "n": "2025",
                        "v": "2025"
                    },
                    {
                        "n": "2024",
                        "v": "2"
                    },
                    {
                        "n": "2023",
                        "v": "3"
                    },
                    {
                        "n": "2022",
                        "v": "4"
                    },
                    {
                        "n": "2021",
                        "v": "5"
                    },
                    {
                        "n": "2020-2016",
                        "v": "6"
                    },
                    {
                        "n": "2015-2011",
                        "v": "7"
                    }
                ]
            },
            {
                "key": "ipay",
                "name": "资费",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "免费",
                        "v": "1"
                    },
                    {
                        "n": "限免",
                        "v": "2"
                    },
                    {
                        "n": "会员",
                        "v": "3"
                    }
                ]
            }
        ],
        "tv": [
            {
                "key": "sort",
                "name": "排序",
                "value": [
                    {
                        "n": "最热",
                        "v": "75"
                    },
                    {
                        "n": "最新上架",
                        "v": "79"
                    },
                    {
                        "n": "高分好评",
                        "v": "85"
                    }
                ]
            },
            {
                "key": "itype",
                "name": "类型",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "爱情",
                        "v": "1"
                    },
                    {
                        "n": "都市",
                        "v": "2"
                    },
                    {
                        "n": "青春",
                        "v": "3"
                    },
                    {
                        "n": "奇幻",
                        "v": "4"
                    },
                    {
                        "n": "武侠",
                        "v": "5"
                    },
                    {
                        "n": "古装",
                        "v": "6"
                    },
                    {
                        "n": "科幻",
                        "v": "7"
                    },
                    {
                        "n": "传奇",
                        "v": "10"
                    }
                ]
            },
            {
                "key": "iarea",
                "name": "地区",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "内地",
                        "v": "0"
                    },
                    {
                        "n": "中国香港",
                        "v": "14"
                    },
                    {
                        "n": "中国台湾",
                        "v": "4"
                    },
                    {
                        "n": "美国",
                        "v": "8"
                    },
                    {
                        "n": "韩国",
                        "v": "5"
                    },
                    {
                        "n": "日本",
                        "v": "10"
                    },
                    {
                        "n": "英国",
                        "v": "1"
                    }
                ]
            },
            {
                "key": "iyear",
                "name": "年代",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "2026",
                        "v": "2026"
                    },
                    {
                        "n": "2025",
                        "v": "2025"
                    },
                    {
                        "n": "2024",
                        "v": "2"
                    },
                    {
                        "n": "2023",
                        "v": "3"
                    },
                    {
                        "n": "2022",
                        "v": "4"
                    },
                    {
                        "n": "2021",
                        "v": "5"
                    },
                    {
                        "n": "2020-2016",
                        "v": "6"
                    },
                    {
                        "n": "2015-2011",
                        "v": "7"
                    }
                ]
            },
            {
                "key": "ipay",
                "name": "资费",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "免费",
                        "v": "1"
                    },
                    {
                        "n": "限免",
                        "v": "2"
                    },
                    {
                        "n": "会员",
                        "v": "3"
                    }
                ]
            }
        ],
        "movie": [
            {
                "key": "sort",
                "name": "排序",
                "value": [
                    {
                        "n": "最热",
                        "v": "75"
                    },
                    {
                        "n": "最新",
                        "v": "83"
                    },
                    {
                        "n": "高分好评",
                        "v": "81"
                    }
                ]
            },
            {
                "key": "itype",
                "name": "类型",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "动作",
                        "v": "4"
                    },
                    {
                        "n": "喜剧",
                        "v": "3"
                    },
                    {
                        "n": "爱情",
                        "v": "5"
                    },
                    {
                        "n": "科幻",
                        "v": "12"
                    },
                    {
                        "n": "犯罪",
                        "v": "6"
                    },
                    {
                        "n": "冒险",
                        "v": "7"
                    },
                    {
                        "n": "恐怖",
                        "v": "11"
                    },
                    {
                        "n": "动画",
                        "v": "15"
                    },
                    {
                        "n": "战争",
                        "v": "8"
                    },
                    {
                        "n": "悬疑",
                        "v": "10"
                    },
                    {
                        "n": "灾难",
                        "v": "25"
                    }
                ]
            },
            {
                "key": "iarea",
                "name": "地区",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "内地",
                        "v": "100024"
                    },
                    {
                        "n": "中国香港",
                        "v": "100025"
                    },
                    {
                        "n": "中国台湾",
                        "v": "100026"
                    },
                    {
                        "n": "美国",
                        "v": "100029"
                    },
                    {
                        "n": "日本",
                        "v": "100027"
                    },
                    {
                        "n": "韩国",
                        "v": "100028"
                    },
                    {
                        "n": "英国",
                        "v": "15"
                    }
                ]
            },
            {
                "key": "iyear",
                "name": "年代",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "2026",
                        "v": "2026"
                    },
                    {
                        "n": "2025",
                        "v": "2025"
                    },
                    {
                        "n": "2024",
                        "v": "2024"
                    },
                    {
                        "n": "2023",
                        "v": "2023"
                    },
                    {
                        "n": "2022",
                        "v": "2022"
                    },
                    {
                        "n": "2021",
                        "v": "2021"
                    }
                ]
            },
            {
                "key": "ipay",
                "name": "资费",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "免费",
                        "v": "1"
                    },
                    {
                        "n": "会员",
                        "v": "8"
                    },
                    {
                        "n": "付费",
                        "v": "4"
                    }
                ]
            }
        ],
        "variety": [
            {
                "key": "sort",
                "name": "排序",
                "value": [
                    {
                        "n": "最热",
                        "v": "75"
                    },
                    {
                        "n": "最近更新",
                        "v": "23"
                    },
                    {
                        "n": "高分好评",
                        "v": "85"
                    }
                ]
            },
            {
                "key": "itype",
                "name": "类型",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "脱口秀",
                        "v": "2"
                    },
                    {
                        "n": "音乐舞台",
                        "v": "11"
                    },
                    {
                        "n": "情感",
                        "v": "12"
                    },
                    {
                        "n": "生活",
                        "v": "22"
                    },
                    {
                        "n": "职场",
                        "v": "20"
                    },
                    {
                        "n": "喜剧",
                        "v": "14"
                    },
                    {
                        "n": "美食",
                        "v": "19"
                    },
                    {
                        "n": "游戏",
                        "v": "10"
                    }
                ]
            },
            {
                "key": "iarea",
                "name": "地区",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "国内",
                        "v": "1"
                    },
                    {
                        "n": "海外",
                        "v": "2"
                    }
                ]
            },
            {
                "key": "iyear",
                "name": "年代",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "2026",
                        "v": "2026"
                    },
                    {
                        "n": "2025",
                        "v": "2025"
                    },
                    {
                        "n": "2024",
                        "v": "2024"
                    },
                    {
                        "n": "2023",
                        "v": "2023"
                    },
                    {
                        "n": "2022",
                        "v": "2022"
                    },
                    {
                        "n": "2021",
                        "v": "2021"
                    }
                ]
            },
            {
                "key": "ipay",
                "name": "资费",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "免费",
                        "v": "1"
                    },
                    {
                        "n": "会员",
                        "v": "6"
                    }
                ]
            }
        ],
        "cartoon": [
            {
                "key": "sort",
                "name": "排序",
                "value": [
                    {
                        "n": "最热",
                        "v": "75"
                    },
                    {
                        "n": "最近更新",
                        "v": "23"
                    },
                    {
                        "n": "高分好评",
                        "v": "85"
                    }
                ]
            },
            {
                "key": "itype",
                "name": "类型",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "玄幻",
                        "v": "9"
                    },
                    {
                        "n": "科幻",
                        "v": "4"
                    },
                    {
                        "n": "奇幻",
                        "v": "21"
                    },
                    {
                        "n": "武侠",
                        "v": "13"
                    },
                    {
                        "n": "仙侠",
                        "v": "23"
                    },
                    {
                        "n": "都市",
                        "v": "24"
                    },
                    {
                        "n": "恋爱",
                        "v": "7"
                    },
                    {
                        "n": "搞笑",
                        "v": "1"
                    },
                    {
                        "n": "冒险",
                        "v": "2"
                    }
                ]
            },
            {
                "key": "iarea",
                "name": "地区",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "内地",
                        "v": "1"
                    },
                    {
                        "n": "日本",
                        "v": "2"
                    },
                    {
                        "n": "欧美",
                        "v": "3"
                    }
                ]
            },
            {
                "key": "iyear",
                "name": "年代",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "2026",
                        "v": "2026"
                    },
                    {
                        "n": "2025",
                        "v": "2025"
                    },
                    {
                        "n": "2024",
                        "v": "2024"
                    },
                    {
                        "n": "2023",
                        "v": "2023"
                    },
                    {
                        "n": "2022",
                        "v": "2022"
                    },
                    {
                        "n": "2021",
                        "v": "2021"
                    }
                ]
            },
            {
                "key": "ipay",
                "name": "资费",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "免费",
                        "v": "867"
                    },
                    {
                        "n": "会员",
                        "v": "6"
                    }
                ]
            },
            {
                "key": "anime_status",
                "name": "状态",
                "value": [
                    {
                        "n": "全部",
                        "v": "-1"
                    },
                    {
                        "n": "更新中",
                        "v": "44"
                    },
                    {
                        "n": "已完结",
                        "v": "45"
                    }
                ]
            }
        ],
        "mini_series": [
            {
                "key": "sort",
                "name": "排序",
                "value": [
                    {
                        "n": "最热",
                        "v": "75"
                    },
                    {
                        "n": "最新上架",
                        "v": "76"
                    }
                ]
            },
            {
                "key": "prefer",
                "name": "频道",
                "value": [
                    {
                        "n": "全部",
                        "v": ""
                    },
                    {
                        "n": "女频",
                        "v": "1"
                    },
                    {
                        "n": "男频",
                        "v": "2"
                    }
                ]
            },
            {
                "key": "story",
                "name": "故事背景",
                "value": [
                    {
                        "n": "全部",
                        "v": ""
                    },
                    {
                        "n": "古装爱情",
                        "v": "1"
                    },
                    {
                        "n": "都市爱情",
                        "v": "2"
                    },
                    {
                        "n": "都市奇幻",
                        "v": "3"
                    },
                    {
                        "n": "古装权谋",
                        "v": "5"
                    },
                    {
                        "n": "年代",
                        "v": "6"
                    },
                    {
                        "n": "青春",
                        "v": "8"
                    },
                    {
                        "n": "职场",
                        "v": "10"
                    },
                    {
                        "n": "民国",
                        "v": "11"
                    },
                    {
                        "n": "乡村",
                        "v": "15"
                    },
                    {
                        "n": "悬疑推理",
                        "v": "18"
                    },
                    {
                        "n": "玄幻",
                        "v": "19"
                    },
                    {
                        "n": "喜剧",
                        "v": "21"
                    }
                ]
            },
            {
                "key": "identity",
                "name": "身份人设",
                "value": [
                    {
                        "n": "全部",
                        "v": ""
                    },
                    {
                        "n": "总裁",
                        "v": "1"
                    },
                    {
                        "n": "大女主",
                        "v": "2"
                    },
                    {
                        "n": "战神",
                        "v": "3"
                    },
                    {
                        "n": "萌娃",
                        "v": "4"
                    },
                    {
                        "n": "神医",
                        "v": "5"
                    },
                    {
                        "n": "赘婿",
                        "v": "7"
                    },
                    {
                        "n": "神豪",
                        "v": "8"
                    },
                    {
                        "n": "大男主",
                        "v": "9"
                    }
                ]
            },
            {
                "key": "attraction",
                "name": "主要看点",
                "value": [
                    {
                        "n": "全部",
                        "v": ""
                    },
                    {
                        "n": "穿越",
                        "v": "3"
                    },
                    {
                        "n": "重生",
                        "v": "4"
                    },
                    {
                        "n": "逆袭",
                        "v": "5"
                    },
                    {
                        "n": "甜宠爱情",
                        "v": "12"
                    },
                    {
                        "n": "马甲",
                        "v": "10"
                    },
                    {
                        "n": "闪婚",
                        "v": "15"
                    }
                ]
            }
        ]
    },
    url: 'https://pbaccess.video.qq.com/trpc.multi_vector_layout.mvl_controller.MVLPageHTTPService/getMVLPage?vversion_platform=2&channel=fyclass&page=fypage',
    filter_url: 'sort={{fl.sort}}&itype={{fl.itype}}&ipay={{fl.ipay}}&iarea={{fl.iarea}}&iyear={{fl.iyear}}&anime_status={{fl.anime_status}}&prefer={{fl.prefer}}&story={{fl.story}}&identity={{fl.identity}}&attraction={{fl.attraction}}',
    headers: {
        'User-Agent': 'PC_UA'
    },
    timeout: 10000,
    class_name: '全部&电视剧&电影&综艺&动漫&少儿&纪录片&腾讯短剧',
    class_url: 'all&tv&movie&variety&cartoon&child&doco&mini_series',
    limit: 20,
    play_parse: true,
    lazy: $js.toString(() => {
        input = {
            parse: 0,
            url: input.split("?")[0],
            jx: 1,
            danmaku: "http://127.0.0.1:9978/proxy?do=danmu&site=js&url=" + input.split("?")[0]
        };
    }),
    推荐: '',
    一级: "js:let d=[];\nvar CH={'all':'100113','tv':'100113','movie':'100173','variety':'100109','cartoon':'100119','child':'100150','doco':'100105','mini_series':'120188'};\nvar cate='tv';\nif(typeof MY_CATE!=='undefined'&&MY_CATE)cate=MY_CATE;\nelse{var cm0=input.match(/channel=([^&]*)/);if(cm0)cate=cm0[1];}\nvar pm=input.match(/page=(\\d+)/);\nvar pg=pm?parseInt(pm[1],10):1;\nfunction fv(k){var m=input.match(new RegExp('&'+k+'=([^&]*)'));return m?m[1]:'';}\nvar ch=CH[cate]||'100113';\nvar fp='';\nif(cate==='mini_series'){\nvar fpo={sort:fv('sort')||'75'};\nif(fv('prefer'))fpo.prefer=fv('prefer');\nif(fv('story'))fpo.story=fv('story');\nif(fv('identity'))fpo.identity=fv('identity');\nif(fv('attraction'))fpo.attraction=fv('attraction');\nfp=Object.keys(fpo).map(function(k){return k+'='+fpo[k];}).join('&');\n}else{\nvar fpt={sort:fv('sort')||'75',itype:fv('itype')||'-1',ipay:fv('ipay')||'-1',iarea:fv('iarea')||'-1',iyear:fv('iyear')||'-1',producer:'-1',characteristic:'-1'};\nif(fv('anime_status'))fpt.anime_status=fv('anime_status');\nfp=Object.keys(fpt).map(function(k){return k+'='+fpt[k];}).join('&');\n}\nvar API='https://pbaccess.video.qq.com/trpc.multi_vector_layout.mvl_controller.MVLPageHTTPService/getMVLPage?vversion_platform=2';\nvar UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36';\nvar ctx=null;\nvar json=null;\nvar ok=false;\nfor(var pi=1;pi<=pg;pi++){\ntry{\nvar payload={page_params:{channel_id:ch,filter_params:fp,page_type:'operation',page_id:'channel_list'},page_context:ctx};\nvar html=request(API,{method:'POST',headers:{'Content-Type':'application/json','User-Agent':UA,'Origin':'https://v.qq.com','Referer':'https://v.qq.com/'},body:JSON.stringify(payload)});\njson=JSON.parse(html);\n}catch(e){json=null;}\nif(!json||json.ret!==0||!json.data){json=null;break;}\nctx=json.data.page_context||null;\nif(pi===pg){ok=true;break;}\nif(!json.data.has_next_page){json=null;break;}\n}\nfunction parseMarkLabel(raw){\nvar out={badge:'',status:'',score:''};\nif(!raw)return out;\ntry{\nvar j=typeof raw==='string'?JSON.parse(raw):raw;\nout.badge=(j['2']&&j['2'].info&&j['2'].info.text)||'';\nvar t4=((j['4']&&j['4'].info&&j['4'].info.text)||'').trim();\nif(/^\\d+(?:\\.\\d+)?分?$/.test(t4)){\nvar n=parseFloat(t4);\nif(n>0&&n<=10)out.score=String(n);else out.status=t4;\n}else if(t4){out.status=t4;}\n}catch(e){}\nreturn out;\n}\nfunction listScore(pr){\nvar s=parseMarkLabel(pr.latest_mark_label).score;\nif(s)return s;\nif(String(pr.third_title_type)==='30'&&pr.third_title){\nvar m=String(pr.third_title).match(/(\\d+(?:\\.\\d+)?)/);\nif(m){var n=parseFloat(m[1]);if(n>0&&n<=10)return String(n);}\n}\nreturn '';\n}\nfunction listBadge(pr){\nvar sc=listScore(pr);\nif(sc)return parseFloat(sc).toFixed(1)+'分';\nvar y=String(pr.year||'');\nif(/^\\d{4}$/.test(y))return y;\nreturn '';\n}\nfunction listGenre(pr){\nif(pr.main_genre)return String(pr.main_genre);\nif(String(pr.third_title_type)==='80'&&pr.third_title)return String(pr.third_title);\nreturn '';\n}\nfunction listStatus(pr){\nvar s=parseMarkLabel(pr.latest_mark_label).status||pr.timelong||'';\nreturn s.length<=11?s:'';\n}\nfunction listDesc(pr,catId,badge){\nvar hasScore=/分$/.test(badge);\nvar mark=parseMarkLabel(pr.latest_mark_label).badge;\nvar genre=listGenre(pr);\nvar yearStr=/^\\d{4}$/.test(String(pr.year||''))?String(pr.year):'';\nvar desc='';\nif(catId==='movie'){\nif(genre)desc=genre;\nelse if(hasScore&&yearStr)desc=yearStr;\nelse desc='正片';\n}else{\nvar ep=listStatus(pr);\nif(ep&&genre&&(ep+'·'+genre).length<=11)desc=ep+'·'+genre;\nelse if(ep)desc=ep;\nelse if(genre)desc=genre;\nelse if(hasScore&&yearStr)desc=yearStr;\nelse if(mark==='预约')desc='预约';\nelse desc='正片';\n}\nif(mark==='VIP'&&(desc+'·VIP').length<=11)desc+='·VIP';\nelse if(mark==='预约'&&desc!=='预约'&&(desc+'·预约').length<=11)desc+='·预约';\nelse if(mark==='会员结局'&&(desc+'·会员结局').length<=11)desc+='·会员结局';\nelse if(mark==='结局点映'&&(desc+'·点映').length<=11)desc+='·点映';\nreturn desc;\n}\nif(json&&json.data&&json.data.modules){\nvar cards=[];\nvar collect=function(o){\nif(!o||typeof o!=='object')return;\nif(Array.isArray(o)){for(var i=0;i<o.length;i++)collect(o[i]);return;}\nif(o.children_list&&o.children_list.poster_card&&o.children_list.poster_card.cards){\nvar cs=o.children_list.poster_card.cards;\nfor(var j=0;j<cs.length;j++)cards.push(cs[j]);\n}\nvar ks=Object.keys(o);\nfor(var k=0;k<ks.length;k++)collect(o[ks[k]]);\n};\ncollect(json.data.modules);\nvar seen={};\nvar pushCard=function(pr){\nif(pr&&pr.cid&&pr.title&&!seen[pr.cid]){\nseen[pr.cid]=1;\nvar badge=listBadge(pr);\nvar item={url:cate+'$'+pr.cid,title:pr.title,desc:listDesc(pr,cate,badge),pic_url:pr.new_pic_vt||pr.new_pic_hz||''};\nif(badge)item.year=badge;\nd.push(item);\n}\n};\nif(cards.length>0){\nfor(var ci=0;ci<cards.length;ci++)pushCard(cards[ci].params);\n}else{\nvar walk=function(o){\nif(!o||typeof o!=='object')return;\nif(Array.isArray(o)){for(var i=0;i<o.length;i++)walk(o[i]);return;}\nif(o.params)pushCard(o.params);\nvar ks=Object.keys(o);\nfor(var k=0;k<ks.length;k++)walk(o[ks[k]]);\n};\nwalk(json.data.modules);\n}\n}\nsetResult(d);",
    二级: "js:let d=[];\nvar cm=input.match(/cid=([^&]+)/);\nvar cid=cm?cm[1]:'';\nif(cid.indexOf('$')>=0)cid=cid.split('$').pop();\nVOD={vod_id:cid,vod_url:input,vod_name:'',type_name:'',vod_actor:'',vod_year:'',vod_director:'',vod_area:'',vod_content:'',vod_remarks:'',vod_pic:'',vod_play_from:'',vod_play_url:''};\n/* 查每集的付费徽章（VIP/SVIP/点映礼/限免），返回 vid→徽章 的映射 */\nfunction getBadgeMap(cid){\nvar map={};\ntry{\nvar url='https://pbaccess.video.qq.com/trpc.videosearch.search_cgi.http/load_playsource_list_info?pageNum=0&id='+cid+'&dataType=2&pageContext=need_async%3Dtrue&scene=2&platform=2&appId=10718&site=qq&vappid=34382579&vsecret=e496b057758aeb04b3a2d623c952a1c47e04ffb0a01e19cf&g_tk=&g_vstk=&g_actk=';\nvar t=request(url,{headers:{'User-Agent':'PC_UA'}});\nvar j=JSON.parse(t);\nvar items=((j.data||{}).normalList||{}).itemList||[];\nif(items.length===0)return map;\nvar fbs=(items[0].videoInfo||{}).firstBlockSites||[];\nif(fbs.length===0)return map;\nvar eps=fbs[0].episodeInfoList||[];\nfor(var i=0;i<eps.length;i++){\nvar ep=eps[i];\nif(!ep.id)continue;\nvar badge='';\ntry{\nvar ml=JSON.parse(ep.markLabel||'{}');\nvar t2=ml.tag_2||{};\nbadge=t2.text||'';\n}catch(e){}\nif(!badge)continue;\n/* 简化徽章文本 */\nif(badge==='限免-干预')badge='限免';\nelse if(badge==='VIP-包月only')badge='VIP';\nelse if(badge==='预')continue; /* 预告已在单独的预告线，不重复标 */\nmap[ep.id]=badge;\n}\n}catch(e){}\nreturn map;\n}\nfunction flatJoin(v){\nif(!v)return '';\nvar arr=Array.isArray(v)?v:[v];\nvar out=[];\nvar flat=function(a){\nfor(var i=0;i<a.length;i++){\nif(Array.isArray(a[i]))flat(a[i]);\nelse if(a[i]!==undefined&&a[i]!==null&&a[i]!=='')out.push(a[i]);\n}\n};\nflat(arr);\nreturn out.join(',');\n}\nvar TYPE_NAME_MAP={'1':'电影','2':'电视剧','3':'动漫','4':'动漫','10':'综艺'};\nvar TYPE_BAD=['内地','中国大陆','大陆','香港','台湾','美国','日本','韩国','英国','欧洲','海外','国内','国外','腾讯出品','网络电影','普通话','粤语','英语','日语','韩语'];\nfunction cleanTypeName(typ,cType){\nvar arr=Array.isArray(typ)?typ:[typ];\nvar out=[];\nvar flat=function(a){\nfor(var i=0;i<a.length;i++){\nif(Array.isArray(a[i]))flat(a[i]);\nelse if(a[i]!==undefined&&a[i]!==null&&a[i]!=='')out.push(a[i]);\n}\n};\nflat(arr);\nvar clean=[];\nfor(var i=0;i<out.length;i++){\nif(TYPE_BAD.indexOf(String(out[i]).trim())<0)clean.push(out[i]);\n}\nif(clean.length>0)return clean.join(',');\nreturn TYPE_NAME_MAP[String(cType)]||'';\n}\nfunction parseEpisodeNo(title,cto){\nvar t=(title||'').trim();\nif(/^先导片[上下]/.test(t))return{num:0,half:/^先导片下/.test(t)?1:0};\nvar m=t.match(/第(\\d+)[期集](上|下)?/);\nif(m)return{num:parseInt(m[1],10),half:m[2]==='下'?1:0};\nif(cto&&/^\\d+$/.test(String(cto).trim()))return{num:parseInt(String(cto).trim(),10),half:0};\nvar m2=t.match(/_(\\d+)$/);\nif(m2)return{num:parseInt(m2[1],10),half:0};\nreturn{num:Infinity,half:0};\n}\nfunction cleanEpTitle(item){\nvar title=(item.title||'').trim();\nvar cto=String(item.cto||'').trim();\nif(item.type==='预告片'){\nvar pm=cto.match(/^(\\d+)集预告$/);\nif(pm)return '第'+parseInt(pm[1],10)+'集预告';\nvar t2=title.replace(/^《[^》]+》/,'');\nvar m0=t2.match(/_(\\d+)$/);\nif(m0)return '第'+parseInt(m0[1],10)+'集预告';\nreturn t2||title;\n}\nif(item.type==='正片'||!item.type){\nif(/^\\d+$/.test(cto))return '第'+parseInt(cto,10)+'集';\nvar m=title.match(/_(\\d+)$/);\nif(m)return '第'+parseInt(m[1],10)+'集';\n}\nvar m2=title.match(/_(\\d+)$/);\nif(m2&&!/第\\d+[期集]/.test(title))return '第'+parseInt(m2[1],10)+'集';\nreturn title;\n}\nfunction groupEpisodes(ordered){\nvar groups={zp:[],pilot:[],add:[],long:[],pure:[],trailer:[],other:[]};\nfor(var idx=0;idx<ordered.length;idx++){\nvar it=ordered[idx];\nvar item={vid:it.vid,title:it.title,type:it.type,cto:it.cto,_idx:idx};\nvar title=(it.title||'').trim();\nvar isPilot=/^先导片[上下]/.test(title);\nif(isPilot){groups.pilot.push(item);}\nelse if(it.type==='正片'){groups.zp.push(item);}\nelse if(!it.type){\nif(/纯享/.test(title))groups.pure.push(item);\nelse if(/加更|花絮/.test(title))groups.add.push(item);\nelse if(/预告/.test(title))groups.trailer.push(item);\nelse if(/特辑/.test(title))groups.other.push(item);\nelse groups.zp.push(item);\n}\nelse if(it.type==='加更正片'){\nif(/^第\\d+[期集].*(加更|花絮)/.test(title))groups.add.push(item);\nelse if(/^超长尊享版/.test(title))groups.long.push(item);\nelse if(/纯享/.test(title))groups.pure.push(item);\nelse groups.other.push(item);\n}\nelse if(it.type==='纯享版'){groups.pure.push(item);}\nelse if(it.type==='预告片'){groups.trailer.push(item);}\nelse{groups.other.push(item);}\n}\ngroups.zp.sort(function(a,b){\nvar pa=parseEpisodeNo(a.title,a.cto),pb=parseEpisodeNo(b.title,b.cto);\nif(pa.num!==pb.num)return pa.num-pb.num;\nif(pa.half!==pb.half)return pa.half-pb.half;\nreturn a._idx-b._idx;\n});\nvar lines=[];\nif(groups.zp.length)lines.push({from:'正片',items:groups.zp});\nif(groups.pilot.length)lines.push({from:'先导片',items:groups.pilot});\nif(groups.add.length)lines.push({from:'加更',items:groups.add});\nif(groups.long.length)lines.push({from:'超长',items:groups.long});\nif(groups.pure.length)lines.push({from:'纯享',items:groups.pure});\nif(groups.trailer.length)lines.push({from:'预告',items:groups.trailer});\nif(groups.other.length)lines.push({from:'其他',items:groups.other});\nreturn lines;\n}\nfunction deriveRemarks(zpItems){\nif(!zpItems||zpItems.length===0)return '';\nvar total=zpItems.length;\nfor(var i=zpItems.length-1;i>=0;i--){\nvar it=zpItems[i];\nvar m=(it.title||'').match(/(第\\d+[期集](?:上|下)?)/);\nif(m)return '更新至'+m[1]+' · 正片'+total+'条';\nvar cto=String(it.cto||'').trim();\nif(/^\\d+$/.test(cto))return '更新至第'+parseInt(cto,10)+'集 · 正片'+total+'条';\nvar m2=(it.title||'').match(/_(\\d+)$/);\nif(m2)return '更新至第'+parseInt(m2[1],10)+'集 · 正片'+total+'条';\n}\nreturn '正片'+total+'条';\n}\ntry{\nvar html=request('https://node.video.qq.com/x/api/float_vinfo2?cid='+cid,{headers:{'User-Agent':'PC_UA'}});\nvar json=JSON.parse(html);\nvar c=json.c||{};\nVOD.vod_name=c.title||'';\nVOD.type_name=cleanTypeName(json.typ,c.type);\nVOD.vod_actor=flatJoin(json.nam);\nVOD.vod_year=c.year||'';\nVOD.vod_content=c.description||'';\nVOD.vod_pic=c.pic||'';\nvar vids=[];\nvar seenVid={};\nvar rawVids=c.video_ids||[];\nfor(var vi=0;vi<rawVids.length;vi++){\nif(!seenVid[rawVids[vi]]){seenVid[rawVids[vi]]=1;vids.push(rawVids[vi]);}\n}\nif(vids.length===0){\nVOD.vod_remarks='本站暂无正片（外站节目）';\nVOD.vod_play_from='';\nVOD.vod_play_url='';\n}else if(vids.length===1&&c.type===1){\nVOD.vod_play_from='正片';\nVOD.vod_play_url='正片$https://v.qq.com/x/cover/'+cid+'/'+vids[0]+'.html';\nVOD.vod_remarks=json.rec||'正片';\n}else{\nvar details=[];\nfor(var bi=0;bi<vids.length;bi+=30){\nvar batch=vids.slice(bi,bi+30);\ntry{\nvar burl='https://union.video.qq.com/fcgi-bin/data?otype=json&tid=1804&appid=20001238&appkey=6c03bbe9658448a4&union_platform=1&idlist='+batch.join(',');\nvar btext=request(burl,{headers:{'User-Agent':'PC_UA'}});\nvar bjson=JSON.parse(btext.replace(/^QZOutputJson=/,'').replace(/;$/,''));\nif(bjson.results){\nfor(var ri=0;ri<bjson.results.length;ri++){\nvar f=bjson.results[ri].fields||{};\nvar cm2=f.category_map||{};\ndetails.push({vid:f.vid,title:f.title,type:cm2['1']||'',cto:f.c_title_output||''});\n}\n}\n}catch(e){}\n}\nvar ordered=[];\nfor(var oi=0;oi<vids.length;oi++){\nvar found=null;\nfor(var di=0;di<details.length;di++){\nif(details[di].vid===vids[oi]){found=details[di];break;}\n}\nordered.push(found||{vid:vids[oi],title:'播放',type:'',cto:''});\n}\nvar lines=groupEpisodes(ordered);\n/* 查每集徽章 */\nvar badgeMap=getBadgeMap(cid);\nvar format=function(items){\nvar parts=[];\nfor(var i=0;i<items.length;i++){\nvar title=cleanEpTitle(items[i]);\nvar badge=badgeMap[items[i].vid];\nif(badge)title=title+'['+badge+']';\nparts.push(title+'$https://v.qq.com/x/cover/'+cid+'/'+items[i].vid+'.html');\n}\nreturn parts.join('#');\n};\nvar froms=[];\nvar urls=[];\nfor(var li=0;li<lines.length;li++){froms.push(lines[li].from);urls.push(format(lines[li].items));}\nVOD.vod_play_from=froms.join('$$$');\nVOD.vod_play_url=urls.join('$$$');\nvar zpLine=null;\nfor(var zi=0;zi<lines.length;zi++){\nif(lines[zi].from==='正片'){zpLine=lines[zi];break;}\n}\nVOD.vod_remarks=deriveRemarks(zpLine?zpLine.items:[]);\n}\n}catch(e){}",
    搜索: "js:let d=[];\nvar wm=input.match(/wd=([^&]*)/);\nvar wd='';\nif(wm){\ntry{wd=decodeURIComponent(wm[1]);}catch(e){wd=wm[1];}\n}\nvar pm=input.match(/page=(\\d+)/);\nvar pg=pm?parseInt(pm[1],10):1;\nvar API='https://pbaccess.video.qq.com/trpc.videosearch.mobile_search.MultiTerminalSearch/MbSearch?vplatform=2';\nvar UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36';\nvar payload={version:'25042201',clientType:1,query:wd,pagenum:pg-1,pagesize:30,extraInfo:{isNewMarkLabel:'1'}};\ntry{\nvar html=request(API,{method:'POST',headers:{'Content-Type':'application/json','User-Agent':UA,'Origin':'https://v.qq.com','Referer':'https://v.qq.com/'},body:JSON.stringify(payload)});\nvar json=JSON.parse(html);\nvar seen={};\nvar collect=function(items){\nif(!items)return;\nfor(var i=0;i<items.length;i++){\ntry{\nvar it=items[i];\nvar vi=it.videoInfo||{};\nvar title=String(vi.title||'').replace(/<\\/?[^>]+>/g,'').trim();\nvar id=it.doc&&it.doc.id;\nif(id&&id.length>11&&title&&!seen[id]){\nseen[id]=1;\nvar sites=vi.playSites||[];\nvar hasQQ=sites.length===0;\nif(!hasQQ){\nfor(var s=0;s<sites.length;s++){\nif(sites[s].enName==='qq'||sites[s].enName==='tencent'){hasQQ=true;break;}\n}\n}\nif(!hasQQ)continue;\nd.push({url:id,title:title,pic_url:vi.imgUrl||'',desc:vi.subTitle||''});\n}\n}catch(e){}\n}\n};\nif(json.data){\nif(json.data.normalList)collect(json.data.normalList.itemList);\nvar boxes=json.data.areaBoxList||[];\nfor(var b=0;b<boxes.length;b++)collect(boxes[b].itemList);\n}\n}catch(e){}\nsetResult(d);",
}
