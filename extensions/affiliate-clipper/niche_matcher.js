(function (root) {
  "use strict";

  var NICHE_RULES = [
    {
      niche_id: "home_appliances",
      template_id: "tpl_dn_home_renovation_realestate",
      keywords: [
        "máy lọc không khí", "lọc bụi", "phun sương", "tạo ẩm", "máy hút ẩm", "chống nồm",
        "robot hút bụi", "máy hút bụi", "quạt tích điện", "máy sưởi", "điều hòa", "máy lọc nước"
      ]
    },
    {
      niche_id: "kitchen_gadgets",
      template_id: "tpl_ugc_handheld_review",
      keywords: [
        "bếp", "nồi", "chảo", "xịt dầu", "kệ bếp", "dao", "thớt", "rửa chén", "hút mùi",
        "tủ lạnh", "gia dụng", "bình giữ nhiệt", "cơm điện", "lau nhà", "bồn rửa", "máy xay", "tỏi ớt"
      ]
    },
    {
      niche_id: "health_wellness",
      template_id: "tpl_dn_herbal_apothecary_funnel",
      keywords: [
        "thảo mộc", "xương khớp", "bổ gan", "cà gai leo", "mọc tóc", "dạ dày", "vitamin",
        "tpcn", "thực phẩm chức năng", "sức khỏe", "trà", "dược liệu", "mất ngủ", "viên uống"
      ]
    },
    {
      niche_id: "beauty_skincare",
      template_id: "tpl_dn_beauty_spa_3d_presenter",
      keywords: [
        "serum", "kem chống nắng", "sữa rửa mặt", "mặt nạ", "tẩy trang", "skincare",
        "mỹ phẩm", "dưỡng ẩm", "toner", "trị mụn", "son", "phấn", "spa", "collagen"
      ]
    },
    {
      niche_id: "fashion_accessories",
      template_id: "tpl_fashion_lookbook_cut",
      keywords: [
        "túi xách", "túi kẹp nách", "váy", "áo", "quần", "giày", "dép", "kẹp tóc",
        "thắt lưng", "hoa tai", "trang sức", "balo", "ví da", "thời trang"
      ]
    },
    {
      niche_id: "car_gadgets",
      template_id: "tpl_dn_car_part_personify_tips",
      keywords: [
        "ô tô", "xe hơi", "xe máy", "kính lái", "gạt mưa", "mùi xe", "nước hoa xe",
        "bơm lốp", "giá đỡ điện thoại", "magsafe", "phụ kiện xe", "camera hành trình"
      ]
    },
    {
      niche_id: "food_snacks",
      template_id: "tpl_dn_street_food_snack_pov",
      keywords: [
        "ăn vặt", "bánh tráng", "khô gà", "chân gà", "rong biển", "sốt", "gia vị",
        "đồ ăn", "snack", "kẹo", "hạt dinh dưỡng", "khô bò", "trà sữa", "cà phê"
      ]
    },
    {
      niche_id: "tech_electronics",
      template_id: "tpl_dn_luxury_asmr_macro_unbox",
      keywords: [
        "bàn phím", "chuột", "tai nghe", "airpods", "loa", "bluetooth", "sạc nhanh",
        "màn hình", "laptop", "điện thoại", "cáp sạc", "pin dự phòng", "webcam", "micro",
        "camera", "osmo", "pocket", "gimbal", "tripod", "chân máy", "ốp bảo vệ"
      ]
    },
    {
      niche_id: "mom_and_baby",
      template_id: "tpl_mom_gentle_story",
      keywords: [
        "mẹ và bé", "bỉm", "tã", "sữa", "bình sữa", "xe đẩy", "đồ chơi trẻ em",
        "bà bầu", "sau sinh", "quần áo bé"
      ]
    },
    {
      niche_id: "drama_family_tips",
      template_id: "tpl_dn_family_drama_live_action",
      keywords: [
        "tẩy trắng", "bột tẩy", "khử khuẩn", "bồn cầu", "chống mốc", "mẹo vặt", "vệ sinh nhà"
      ]
    },
    {
      niche_id: "nostalgia_8x9x",
      template_id: "tpl_dn_nostalgia_wisdom_story",
      keywords: [
        "phong thủy", "hồ lô", "trầm hương", "sách", "tiểu thuyết", "retro", "cổ điển",
        "4 nút", "tranh tô màu", "quà tặng"
      ]
    }
  ];

  function suggestNicheAndTemplate(title) {
    var text = String(title || "").toLowerCase();
    for (var i = 0; i < NICHE_RULES.length; i++) {
      var rule = NICHE_RULES[i];
      for (var j = 0; j < rule.keywords.length; j++) {
        if (text.indexOf(rule.keywords[j]) !== -1) {
          return {
            niche_id: rule.niche_id,
            template_id: rule.template_id
          };
        }
      }
    }
    return {
      niche_id: "kitchen_gadgets",
      template_id: "tpl_ugc_handheld_review"
    };
  }

  root.AffiliateNicheMatcher = {
    suggestNicheAndTemplate: suggestNicheAndTemplate
  };
})(typeof window !== "undefined" ? window : globalThis);
